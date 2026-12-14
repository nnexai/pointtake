// Non-activating macOS controls. Chrome owns capture; use only local mouse events.
import AppKit

@MainActor
func makePanel() -> NSPanel {
    let window = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                         backing: .buffered, defer: false)
    window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
    window.level = .floating
    window.hidesOnDeactivate = false
    window.isOpaque = false
    window.backgroundColor = .clear
    window.isReleasedWhenClosed = false
    return window
}

// Only the panel uses global coordinates. Mouse events, borders and the cached
// alignment all use flipped logical points within a single display.
struct Display: Equatable {
    let id: UInt32
    let frame: NSRect
    let scale: CGFloat

    @MainActor static func current() -> [Display] {
        NSScreen.screens.compactMap { screen in
            guard let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber
            else { return nil }
            return Display(id: number.uint32Value, frame: screen.frame, scale: screen.backingScaleFactor)
        }
    }
}

final class GuideView: NSView {
    weak var guide: Guide?
    let screen: Display
    let help = NSTextField(wrappingLabelWithString: "")
    var area: NSRect?, drag: NSRect?, hit: NSPoint?

    init(display: Display, guide: Guide) {
        self.screen = display
        self.guide = guide
        super.init(frame: NSRect(origin: .zero, size: display.frame.size))
        help.font = .boldSystemFont(ofSize: 15)
        help.alignment = .center
        help.textColor = .white
        help.backgroundColor = .black
        help.drawsBackground = true
        addSubview(help)
    }

    required init?(coder: NSCoder) { fatalError() }

    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func hitTest(_ point: NSPoint) -> NSView? { self }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .crosshair) }

    func moveHelp(toTop: Bool) {
        let y = toTop ? 50 : bounds.height - help.frame.height - 50
        help.setFrameOrigin(NSPoint(x: bounds.midX - help.frame.width / 2, y: y))
    }

    func prompt(_ text: String, saving: Bool = false) {
        help.stringValue = saving ? text : text + "\nClick here to move help. Right-click to cancel."
        let limit = NSRect(x: 0, y: 0, width: bounds.width - 32, height: bounds.height)
        let size = help.cell!.cellSize(forBounds: limit)
        help.setFrameSize(NSSize(width: ceil(size.width) + 12, height: ceil(size.height) + 4))
        moveHelp(toTop: (hit?.y ?? area?.midY ?? 0) >= bounds.midY)
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        // A completely clear window passes clicks through on macOS.
        NSColor.black.withAlphaComponent(0.08).setFill()
        bounds.fill(using: .copy)
        NSColor.systemYellow.setStroke()
        if let box = area ?? drag {
            let border = NSBezierPath(rect: box.insetBy(dx: 1.5, dy: 1.5))
            border.lineWidth = 3
            border.stroke()
        }
        if let p = hit {
            let ring = NSBezierPath(ovalIn: NSRect(x: p.x - 18, y: p.y - 18, width: 36, height: 36))
            ring.lineWidth = 4
            ring.stroke()
        }
    }

    override func rightMouseDown(with event: NSEvent) {
        if let guide = guide, guide.accepts(self) { guide.closeGuide("Cancelled") }
    }

    override func mouseDown(with event: NSEvent) {
        guide?.begin(self, at: convert(event.locationInWindow, from: nil), count: event.clickCount)
    }

    override func mouseDragged(with event: NSEvent) {
        guide?.move(self, to: convert(event.locationInWindow, from: nil))
    }

    override func mouseUp(with event: NSEvent) {
        guide?.end(self, at: convert(event.locationInWindow, from: nil))
    }
}

@MainActor
final class Guide: NSObject {
    let bar = makePanel()
    let status = NSTextField(labelWithString: "REC")
    let align = NSButton(title: "Redraw area", target: nil, action: nil)
    var send: (Data) -> Void = { FileHandle.standardOutput.write($0) }
    var displays: () -> [Display] = { Display.current() }
    var size = [Int]()
    var monitor = false, tab = false
    var started = 0.0, resumeClock = 0.0

    private var layout = [Display]()
    private var matches = [Display]()
    private var alignment: (display: Display, area: NSRect)?
    private var panels = [NSPanel]()
    var views: [GuideView] { panels.compactMap { $0.contentView as? GuideView } }

    struct Press {
        let view: GuideView
        let point: NSPoint
        let at: Double
        var moved = false
    }
    private(set) var press: Press?
    private enum Save { case mark, time }
    private var pending: Save?
    private var expiredReplies = 0
    private(set) var timer: Timer?

    private func fits(_ rect: NSRect) -> Bool {
        let w = CGFloat(size[0]), h = CGFloat(size[1])
        return abs(rect.width * h - rect.height * w) <= 8 * max(w, h)
    }

    func moveBar(to screen: NSScreen) {
        let visible = screen.visibleFrame
        bar.setFrameOrigin(NSPoint(x: visible.maxX - bar.frame.width - 16, y: visible.minY + 16))
    }

    func feedback(_ text: String) {
        resumeClock = Date().timeIntervalSince1970 + 3
        status.stringValue = text
    }

    @objc func updateClock() {
        let now = Date().timeIntervalSince1970
        guard now >= resumeClock else { return }
        let seconds = max(0, Int(now - started))
        status.stringValue = String(format: "● %02d:%02d", seconds / 60, seconds % 60)
    }

    private func updateLayout() {
        let current = displays()
        if current != layout { alignment = nil }
        layout = current
        matches = monitor ? layout.filter { fits($0.frame) } : []
        let hidden = !matches.isEmpty
        if align.isHidden != hidden {
            align.isHidden = hidden
            if let stack = bar.contentView as? NSStackView {
                // Leave the origin alone unless revealing Redraw area would
                // push Stop & save past the edge of the display.
                let visible = NSScreen.screens.first { $0.visibleFrame.contains(bar.frame) }?.visibleFrame
                bar.setContentSize(stack.fittingSize)
                if let visible = visible, bar.frame.maxX > visible.maxX {
                    bar.setFrameOrigin(NSPoint(x: visible.maxX - bar.frame.width, y: bar.frame.minY))
                }
            }
        }
    }

    @objc func screensChanged(_ notification: Notification? = nil) {
        alignment = nil
        updateLayout()
        closeGuide("New layout")
        // AppKit usually relocates the bar on disconnect. Recover it if stranded.
        if !NSScreen.screens.contains(where: { $0.visibleFrame.intersects(bar.frame) }),
           let screen = NSScreen.main { moveBar(to: screen) }
    }

    func show(on screen: NSScreen) {
        let mark = NSButton(title: "Mark", target: self, action: #selector(arm))
        let time = NSButton(title: "Save time", target: self, action: #selector(saveTime))
        time.toolTip = "Save this moment and place the mark in replay"
        mark.toolTip = "Mark on the shared display, wherever this bar is."
        align.target = self
        align.action = #selector(reset)
        updateLayout()
        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged(_:)),
            name: NSApplication.didChangeScreenParametersNotification, object: nil)
        updateClock()
        Timer.scheduledTimer(timeInterval: 0.5, target: self, selector: #selector(updateClock),
                             userInfo: nil, repeats: true)
        status.alignment = .center
        status.font = .boldSystemFont(ofSize: 13)
        status.widthAnchor.constraint(equalToConstant: 104).isActive = true
        let stop = NSButton(title: "Stop & save", target: self, action: #selector(stopRecording))
        stop.bezelColor = .systemRed
        let stack = NSStackView(views: [status, mark, time, align, stop])
        stack.edgeInsets = NSEdgeInsets(top: 7, left: 12, bottom: 7, right: 10)
        stack.wantsLayer = true
        stack.layer?.cornerRadius = 12
        bar.setContentSize(stack.fittingSize)
        bar.contentView = stack
        setTheme("dark")
        moveBar(to: screen)
        bar.isMovableByWindowBackground = true
        bar.orderFrontRegardless()
    }

    func setTheme(_ theme: String) {
        let light = theme == "light"
        bar.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
        let ink = NSColor(calibratedRed: 0.06, green: 0.17, blue: 0.19, alpha: 1)
        status.textColor = light ? ink : .white
        bar.contentView?.layer?.backgroundColor = (light ? NSColor.white : ink).cgColor
    }

    // One deadline for all displays. The recorder replies in submission order
    // without request IDs, so discard late replies after a save times out.
    private func deadline(result: String? = nil) {
        timer?.invalidate()
        timer = Timer.scheduledTimer(timeInterval: result == nil ? 15 : 0.45, target: self,
                                     selector: #selector(expire(_:)), userInfo: result, repeats: false)
    }

    @objc private func expire(_ sender: Timer) {
        guard sender === timer else { return }
        if pending != nil {
            pending = nil
            expiredReplies += 1
            closeGuide("Check Marks")
        } else {
            closeGuide(sender.userInfo as? String ?? "Timed out")
        }
    }

    func closeGuide(_ message: String) {
        // A resize or disconnect can dismiss the guides during a save.
        // Keep its deadline and consume the reply before accepting another.
        if pending == nil {
            timer?.invalidate()
            timer = nil
        }
        press = nil
        for panel in panels { panel.close() }
        panels.removeAll()
        feedback(message)
        bar.orderFrontRegardless()
    }

    private func submit(_ at: Double, position: NSPoint? = nil) {
        var event: [String: Any] = ["output": "mac", "frame": size, "at": at]
        if let point = position {
            event["x"] = Double(point.x)
            event["y"] = Double(point.y)
        }
        pending = position == nil ? .time : .mark
        deadline()
        if let data = try? JSONSerialization.data(withJSONObject: event) {
            send(data + [10])
        }
    }

    @objc func saveTime() {
        guard pending == nil, panels.isEmpty else { return }
        feedback("Saving…")
        submit(Date().timeIntervalSince1970 * 1000)
    }

    @objc func stopRecording(_ button: NSButton) {
        button.isEnabled = false
        feedback("Stopping…")
        send(Data("stop\n".utf8))
    }

    @objc func reset() {
        guard pending == nil, panels.isEmpty else { return }
        alignment = nil
        arm()
    }

    @objc func arm() {
        guard pending == nil, panels.isEmpty else { return }
        updateLayout()
        guard !layout.isEmpty else {
            feedback("No display")
            return
        }
        bar.orderOut(nil)
        for display in layout {
            let panel = makePanel()
            let view = GuideView(display: display, guide: self)
            panel.hasShadow = false
            panel.setFrame(display.frame, display: false)
            panel.contentView = view
            panels.append(panel)
        }
        instruct()
        for panel in panels { panel.orderFrontRegardless() }
    }

    private func instruct() {
        for view in views {
            if !matches.isEmpty {
                // Shield the other displays too, so a stray click near the
                // hidden bar cannot activate the app underneath it.
                if matches.contains(view.screen) {
                    view.area = view.bounds
                    view.prompt(matches.count == 1 ? "Click a target on this shared display."
                        : "Several displays fit. Click a target only on the one shared in Chrome.")
                } else {
                    view.prompt("Look for the yellow border on the display shared in Chrome.")
                }
            } else {
                view.area = alignment?.display == view.screen ? alignment?.area : nil
                if view.area != nil {
                    view.prompt("Check the border, then click a target. Drag to redraw.")
                } else {
                    view.prompt(tab ? "Shared tab here? Drag around the page, excluding the toolbar."
                        : "Sharing here? Drag around the entire shared picture.")
                }
            }
        }
        deadline()
    }

    func accepts(_ view: GuideView) -> Bool {
        guard pending == nil, views.contains(view), !views.contains(where: { $0.hit != nil }) else {
            return false
        }
        guard displays() == layout else {
            screensChanged()
            return false
        }
        return true
    }

    func begin(_ view: GuideView, at point: NSPoint, count: Int) {
        guard accepts(view), count == 1, press == nil, view.bounds.contains(point) else { return }
        if view.help.frame.contains(point) {
            view.moveHelp(toTop: view.help.frame.midY >= view.bounds.midY)
            return
        }
        guard matches.isEmpty || view.area != nil else { return }
        press = Press(view: view, point: point, at: Date().timeIntervalSince1970 * 1000)
    }

    func move(_ view: GuideView, to b: NSPoint) {
        guard let down = press, down.view === view else { return }
        let a = down.point
        guard down.moved || max(abs(b.x - a.x), abs(b.y - a.y)) > 6 else { return }
        press?.moved = true
        guard matches.isEmpty else { return }
        if alignment != nil {
            alignment = nil
            instruct()
        }
        view.drag = NSRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(b.x - a.x), height: abs(b.y - a.y))
        view.needsDisplay = true
    }

    func end(_ view: GuideView, at point: NSPoint) {
        guard accepts(view), press != nil else { return }
        defer {
            press?.view.drag = nil
            press?.view.needsDisplay = true
            press = nil
        }
        move(view, to: point)
        guard let down = press, down.view === view else { return }
        if matches.isEmpty && (down.moved || view.area == nil) {
            guard let rect = view.drag, view.bounds.contains(rect),
                  min(rect.width, rect.height) >= 40, fits(rect) else {
                view.prompt("Shape differs. Drag around the full picture on one display.")
                deadline()
                return
            }
            alignment = (view.screen, rect)
            instruct()
            return
        }
        let a = down.point
        guard !down.moved, let box = view.area, box.contains(a), box.contains(point),
              Date().timeIntervalSince1970 * 1000 - down.at < 1000 else {
            view.prompt("Click once inside the yellow border on the shared display.")
            deadline()
            return
        }
        view.hit = a
        for overlay in views { overlay.prompt("Saving mark…", saving: true) }
        submit(down.at, position: NSPoint(x: (a.x - box.minX) / box.width, y: (a.y - box.minY) / box.height))
    }

    func receive(_ message: [String: Any]) {
        if let theme = message["theme"] as? String {
            setTheme(theme)
        } else if let frame = message["frame"] as? [Int] {
            size = frame
            alignment = nil
            updateLayout()
            closeGuide("Size changed")
        } else if let reply = message["reply"] as? String {
            if expiredReplies > 0 {
                expiredReplies -= 1
                return
            }
            guard let save = pending else { return }
            pending = nil
            let result: String
            switch reply {
            case "t": result = "Time saved"
            case "p" where save == .mark: result = "Mark saved"
            default: result = "Check Marks"
            }
            if panels.isEmpty {
                closeGuide(result)
            } else {
                for view in views { view.prompt(result, saving: true) }
                deadline(result: result)
            }
        }
    }
}
