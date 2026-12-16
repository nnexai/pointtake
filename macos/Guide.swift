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

// Only the panel uses global coordinates. Mouse events, borders and previews
// use flipped logical points within a single display.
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
    var area: NSRect?, hit: NSPoint?
    var preview = false
    var image: NSImage?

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
        let hint = preview ? "To cancel, click this message or right-click." : "Click here to move help. Right-click to cancel."
        help.stringValue = saving ? text : text + "\n" + hint
        let limit = NSRect(x: 0, y: 0, width: bounds.width - 32, height: bounds.height)
        let size = help.cell!.cellSize(forBounds: limit)
        help.setFrameSize(NSSize(width: ceil(size.width) + 12, height: ceil(size.height) + 4))
        if preview {
            help.setFrameOrigin(NSPoint(x: bounds.midX - help.frame.width / 2, y: 30))
        } else {
            moveHelp(toTop: (hit?.y ?? area?.midY ?? 0) >= bounds.midY)
        }
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        // A completely clear window passes clicks through on macOS.
        NSColor.black.withAlphaComponent(image == nil ? 0.08 : 0.94).setFill()
        bounds.fill(using: .copy)
        NSColor.systemYellow.setStroke()
        if let box = area {
            image?.draw(in: box, from: .zero, operation: .copy, fraction: 1,
                        respectFlipped: true, hints: nil)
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
    var send: (Data) -> Void = { FileHandle.standardOutput.write($0) }
    var displays: () -> [Display] = { Display.current() }
    var size = [Int]()
    var monitor = false, live = false
    var started = 0.0, resumeClock = 0.0

    private var layout = [Display]()
    private var matches = [Display]()
    private var preview: GuideView?
    private var serial = 0
    private var requested: Int?
    private var refresh: Timer?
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

    @objc func screensChanged(_ notification: Notification? = nil) {
        closeGuide("New layout")
        // AppKit usually relocates the bar on disconnect. Recover it if stranded.
        if !NSScreen.screens.contains(where: { $0.visibleFrame.intersects(bar.frame) }),
           let screen = NSScreen.main { moveBar(to: screen) }
    }

    func show(on screen: NSScreen) {
        let mark = NSButton(title: "Mark", target: self, action: #selector(arm))
        let time = NSButton(title: "Save time", target: self, action: #selector(saveTime))
        time.toolTip = "Save this moment and place the mark in replay"
        mark.toolTip = "Click a target in the shared picture"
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
        let stack = NSStackView(views: [status, mark, time, stop])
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
        stopPreview()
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
        stopPreview()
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

    private func stopPreview() {
        refresh?.invalidate()
        refresh = nil
        requested = nil
        preview = nil
    }

    @objc private func requestPicture() {
        guard preview != nil else { return }
        serial += 1
        requested = serial
        refresh = Timer.scheduledTimer(timeInterval: 2, target: self, selector: #selector(unavailable),
                                       userInfo: nil, repeats: false)
        send(Data("{\"preview\":\(serial)}\n".utf8))
    }

    @objc private func unavailable() {
        closeGuide("Use Save time")
    }

    private func picture(_ id: Int, jpeg: String) {
        guard let view = preview, id == requested else { return }
        refresh?.invalidate()
        requested = nil
        guard let data = Data(base64Encoded: jpeg),
              let bitmap = NSBitmapImageRep(data: data),
              bitmap.pixelsWide == size[0], bitmap.pixelsHigh == size[1] else {
            unavailable()
            return
        }
        let image = NSImage(size: bitmap.size)
        image.addRepresentation(bitmap)
        view.image = image
        if view.area == nil {
            let frame = view.bounds
            let scale = min((frame.width - 32) / CGFloat(size[0]), (frame.height - 104) / CGFloat(size[1]))
            guard scale > 0 else { unavailable(); return }
            let w = CGFloat(size[0]) * scale, h = CGFloat(size[1]) * scale
            view.area = NSRect(x: (frame.width - w) / 2, y: 88 + (frame.height - 104 - h) / 2,
                               width: w, height: h)
            view.prompt(live ? "Click the target in the live preview." : "Click the target in this snapshot.")
        }
        view.needsDisplay = true
        // At most one frame in flight. A screen must never show a repeating image.
        if live {
            refresh = Timer.scheduledTimer(timeInterval: 0.085, target: self, selector: #selector(requestPicture),
                                           userInfo: nil, repeats: false)
        }
    }

    @objc func arm() {
        guard pending == nil, panels.isEmpty else { return }
        layout = displays()
        matches = monitor ? layout.filter { fits($0.frame) } : []
        guard !layout.isEmpty else {
            feedback("No display")
            return
        }
        let anchor = layout.first { $0.frame == bar.screen?.frame } ?? layout[0]
        bar.orderOut(nil)
        for display in layout {
            let panel = makePanel()
            let view = GuideView(display: display, guide: self)
            panel.hasShadow = false
            panel.setFrame(display.frame, display: false)
            panel.contentView = view
            panels.append(panel)
        }
        for view in views {
            if matches.contains(view.screen) {
                view.area = view.bounds
                view.prompt(matches.count == 1 ? "Click a target on this shared display."
                    : "Several displays fit. Click a target only on the one shared in Chrome.")
            } else if matches.isEmpty && view.screen == anchor {
                preview = view
                view.preview = true
                view.prompt("Loading the shared picture…")
            } else {
                // Shield the other displays so a stray click cannot activate an app.
                view.prompt("Click inside the yellow border on the other display.")
            }
        }
        deadline()
        for panel in panels { panel.orderFrontRegardless() }
        requestPicture()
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
            if view.preview {
                closeGuide("Cancelled")
            } else {
                view.moveHelp(toTop: view.help.frame.midY >= view.bounds.midY)
            }
            return
        }
        guard view.area != nil else { return }
        press = Press(view: view, point: point, at: Date().timeIntervalSince1970 * 1000)
    }

    func move(_ view: GuideView, to b: NSPoint) {
        guard let down = press, down.view === view else { return }
        let a = down.point
        guard down.moved || max(abs(b.x - a.x), abs(b.y - a.y)) > 6 else { return }
        press?.moved = true
    }

    func end(_ view: GuideView, at point: NSPoint) {
        guard accepts(view), press != nil else { return }
        defer { press = nil }
        move(view, to: point)
        guard let down = press, down.view === view else { return }
        let a = down.point
        guard !down.moved, let box = view.area, box.contains(a), box.contains(point),
              Date().timeIntervalSince1970 * 1000 - down.at < 1000 else {
            view.prompt("Click once inside the yellow border.")
            deadline()
            return
        }
        view.hit = a
        for overlay in views { overlay.prompt("Saving mark…", saving: true) }
        submit(down.at, position: NSPoint(x: (a.x - box.minX) / box.width, y: (a.y - box.minY) / box.height))
    }

    func receive(_ message: [String: Any]) {
        if message["arm"] as? Bool == true {
            arm()
        } else if let theme = message["theme"] as? String {
            setTheme(theme)
        } else if let frame = message["frame"] as? [Int] {
            size = frame
            closeGuide("Size changed")
        } else if let serial = message["preview"] as? Int, let jpeg = message["jpeg"] as? String {
            picture(serial, jpeg: jpeg)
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
