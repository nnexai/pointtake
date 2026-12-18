// Non-activating macOS controls. No screen pixels or global event tap.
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

// ScreenCaptureKit and Core Graphics count down from the primary display’s top.
// Each overlay draws and accepts events in its own flipped logical points.
struct Display: Equatable {
    let id: UInt32
    let frame: NSRect
    let scale: CGFloat

    func local(_ source: CGRect, primaryTop: CGFloat) -> CGRect {
        source.offsetBy(dx: -frame.minX, dy: frame.maxY - primaryTop)
    }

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
    var strokes = [[NSPoint]]()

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
        let hint = "Click here to move help. Right-click to cancel."
        help.stringValue = saving ? text : text + "\n" + hint
        let limit = NSRect(x: 0, y: 0, width: bounds.width - 32, height: bounds.height)
        let size = help.cell!.cellSize(forBounds: limit)
        help.setFrameSize(NSSize(width: ceil(size.width) + 12, height: ceil(size.height) + 4))
        moveHelp(toTop: (hit?.y ?? area?.midY ?? 0) >= bounds.midY)
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        // A completely clear window passes clicks through on macOS.
        NSColor.black.withAlphaComponent(0.012).setFill()
        bounds.fill(using: .copy)
        NSColor.systemYellow.setStroke()
        if let box = area {
            let border = NSBezierPath(rect: box.insetBy(dx: 1.5, dy: 1.5))
            border.lineWidth = 3
            border.stroke()
        }
        for width in [CGFloat(7), CGFloat(4)] {
            (width == 7 ? NSColor.black : NSColor.systemYellow).setStroke()
            for line in strokes where line.count > 1 {
                let path = NSBezierPath()
                path.lineWidth = width
                path.lineCapStyle = .round
                path.lineJoinStyle = .round
                path.move(to: line[0])
                for p in line.dropFirst() { path.line(to: p) }
                path.stroke()
            }
        }
        if let p = hit, strokes.first?.count == 1 {
            let ring = NSBezierPath(ovalIn: NSRect(x: p.x - 18, y: p.y - 18, width: 36, height: 36))
            ring.lineWidth = 4
            ring.stroke()
        }
    }

    override func rightMouseDown(with event: NSEvent) {
        if let guide = guide, guide.accepts(self) { guide.closeGuide("Cancelled") }
    }

    private func eventTime(_ event: NSEvent) -> Double {
        let age = ProcessInfo.processInfo.systemUptime - event.timestamp
        return (Date().timeIntervalSince1970 - ((0...1.5).contains(age) ? age : 0)) * 1000
    }

    override func mouseDown(with event: NSEvent) {
        guide?.begin(self, at: convert(event.locationInWindow, from: nil), time: eventTime(event))
    }

    override func mouseDragged(with event: NSEvent) {
        guide?.move(self, to: convert(event.locationInWindow, from: nil), time: eventTime(event))
    }

    override func mouseUp(with event: NSEvent) {
        guide?.end(self, at: convert(event.locationInWindow, from: nil), time: eventTime(event))
    }
}

@MainActor
final class Guide: NSObject {
    let bar = makePanel()
    let status = NSTextField(labelWithString: "REC")
    let level = NSLevelIndicator()
    private var quiet = false
    var send: (Data) -> Void = { FileHandle.standardOutput.write($0) }
    var displays: () -> [Display] = { Display.current() }
    var size = [Int]()
    var linked = false
    private var rect: CGRect?
    private var sourceSize = [Int]()
    private lazy var mark = NSButton(title: "Mark", target: self, action: #selector(arm))
    var started = 0.0, resumeClock = 0.0

    private var layout = [Display]()
    private(set) var delay: Timer?
    private var firstPress = 0.0
    private var lines = [[[Double]]]()
    private var drawing: GuideView?
    private var panels = [NSPanel]()
    var views: [GuideView] { panels.compactMap { $0.contentView as? GuideView } }

    struct Press {
        let view: GuideView
        let point: NSPoint
        let at: Double
    }
    private(set) var press: Press?
    private enum Save { case mark, time }
    private var pending: Save?
    private var expiredReplies = 0
    private(set) var timer: Timer?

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
        status.stringValue = quiet && seconds % 4 >= 2 ? "Mic quiet" :
            String(format: "● %02d:%02d", seconds / 60, seconds % 60)
    }

    @objc func screensChanged(_ notification: Notification? = nil) {
        flush()
        closeGuide("New layout")
        // AppKit usually relocates the bar on disconnect. Recover it if stranded.
        if !NSScreen.screens.contains(where: { $0.visibleFrame.intersects(bar.frame) }),
           let screen = NSScreen.main { moveBar(to: screen) }
    }

    func show(on screen: NSScreen, native: Bool = false) {
        let time = NSButton(title: "Save frame", target: self, action: #selector(saveTime))
        time.toolTip = "Keep the whole picture with the narration"
        mark.toolTip = "Click or drag on the shared source"
        mark.isEnabled = linked || rect != nil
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
        level.levelIndicatorStyle = .continuousCapacity
        level.minValue = 0
        level.maxValue = 1
        level.toolTip = "Microphone level"
        level.widthAnchor.constraint(equalToConstant: 32).isActive = true
        let stack = NSStackView(views: native ? [status, level, mark, time, stop] : [status, mark, time, stop])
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
        delay?.invalidate()
        delay = nil
        drawing = nil
        lines = []
        press = nil
        for panel in panels { panel.close() }
        panels.removeAll()
        feedback(message)
        bar.orderFrontRegardless()
    }

    private func submit(_ at: Double, mark: Bool = false) {
        var event: [String: Any] = ["output": "mac", "frame": size, "at": at]
        if mark {
            event["size"] = sourceSize
            event["x"] = lines[0][0][0]
            event["y"] = lines[0][0][1]
            if lines.count > 1 || lines[0].count > 1 {
                // The shared recording format uses integer milliseconds.
                event["strokes"] = lines.map { line in
                    line.map { [$0[0], $0[1], Int($0[2])] as [Any] }
                }
            }
        }
        pending = mark ? .mark : .time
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
        flush()
        button.isEnabled = false
        feedback("Stopping…")
        send(Data("stop\n".utf8))
    }

    @objc func arm() {
        guard pending == nil, panels.isEmpty else { return }
        if linked {
            send(Data("{\"command\":\"arm\"}\n".utf8))
            return
        }
        layout = displays()
        guard let source = rect, let primary = layout.first,
              layout.contains(where: { $0.local(source, primaryTop: primary.frame.maxY)
                  .intersects(CGRect(origin: .zero, size: $0.frame.size)) }) else {
            feedback("Source hidden")
            return
        }
        bar.orderOut(nil)
        for display in layout {
            let panel = makePanel()
            let view = GuideView(display: display, guide: self)
            panel.hasShadow = false
            panel.level = .screenSaver
            panel.setFrame(display.frame, display: false)
            panel.contentView = view
            let area = display.local(source, primaryTop: primary.frame.maxY)
            if area.intersects(view.bounds) {
                // Keep the *full* source rectangle for projection, even for
                // a window spanning displays or partly beyond an edge.
                view.area = area
                view.prompt("Click to mark or drag to draw. Nearby strokes save together.")
            } else {
                view.prompt("Mark on the shared display.")
            }
            panels.append(panel)
        }
        deadline()
        for panel in panels { panel.orderFrontRegardless() }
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

    func begin(_ view: GuideView, at point: NSPoint, time at: Double) {
        guard accepts(view), press == nil, view.bounds.contains(point) else { return }
        if view.help.frame.contains(point) {
            view.moveHelp(toTop: view.help.frame.midY >= view.bounds.midY)
            return
        }
        guard let box = view.area, box.contains(point), lines.count < 64,
              lines.reduce(0, { $0 + $1.count }) < 4096 else { return }
        delay?.invalidate()
        delay = nil
        deadline()
        if lines.isEmpty { firstPress = at }
        drawing = view
        press = Press(view: view, point: point, at: at)
        view.strokes.append([point])
        lines.append([sample(point, box: box, at: at)])
    }

    private func sample(_ p: NSPoint, box: NSRect, at: Double) -> [Double] {
        let elapsed = max(lines.last?.last?[2] ?? 0, min(120000, (at - firstPress).rounded()))
        return [Double((p.x - box.minX) / box.width), Double((p.y - box.minY) / box.height), elapsed]
    }

    func move(_ view: GuideView, to b: NSPoint, time: Double) {
        guard let down = press, down.view === view, let box = view.area,
              let a = view.strokes.last?.last, lines.reduce(0, { $0 + $1.count }) < 4096 else { return }
        let p = NSPoint(x: max(box.minX, min(box.maxX, b.x)), y: max(box.minY, min(box.maxY, b.y)))
        let threshold: CGFloat = lines.last?.count == 1 ? 4 : 1
        guard max(abs(p.x - a.x), abs(p.y - a.y)) >= threshold else { return }
        let next = sample(p, box: box, at: time)
        if Int(next[2]) / 1000 > Int(lines.last!.last![2]) / 1000 { deadline() }
        lines[lines.count - 1].append(next)
        view.strokes[view.strokes.count - 1].append(p)
        view.needsDisplay = true
    }

    func end(_ view: GuideView, at point: NSPoint, time: Double) {
        guard accepts(view), let down = press, down.view === view else { return }
        move(view, to: point, time: time)
        press = nil
        if (lines.count == 1 && lines[0].count == 1) || lines.count == 64 {
            flush()
        } else {
            delay = Timer.scheduledTimer(timeInterval: 0.65, target: self, selector: #selector(flush),
                                         userInfo: nil, repeats: false)
        }
    }

    @objc func flush() {
        delay?.invalidate()
        delay = nil
        guard pending == nil, let view = drawing, !lines.isEmpty, view.hit == nil else { return }
        press = nil
        view.hit = view.strokes.first?.first
        for overlay in views { overlay.prompt("Saving…", saving: true) }
        submit(firstPress, mark: true)
    }

    func receive(_ message: [String: Any]) {
        if message["ping"] as? Bool == true {
            if bar.isVisible || !panels.isEmpty { send(Data("pong\n".utf8)) }
        } else if message["arm"] as? Bool == true {
            arm()
        } else if message["flush"] as? Bool == true {
            flush()
            send(Data("flushed\n".utf8))
        } else if let theme = message["theme"] as? String {
            setTheme(theme)
        } else if let text = message["feedback"] as? String {
            feedback(text)
        } else if let state = message["linked"] as? Bool {
            linked = state
            mark.isEnabled = state || rect != nil
        } else if message["sample"] != nil, let dimensions = message["size"] as? [Int] {
            level.doubleValue = message["level"] as? Double ?? 0
            quiet = message["quiet"] as? Bool == true
            level.toolTip = quiet ? "Microphone quiet. Check your input." : "Microphone level"
            var next: CGRect?
            if let box = message["rect"] as? [Double], box.count == 4, box[2] > 0, box[3] > 0 {
                next = CGRect(x: box[0], y: box[1], width: box[2], height: box[3])
            }
            if next != rect || sourceSize != dimensions {
                if !panels.isEmpty {
                    flush()
                    closeGuide("Source moved")
                }
                rect = next
                sourceSize = dimensions
                mark.isEnabled = linked || next != nil
            }
        } else if let reply = message["reply"] as? String {
            if expiredReplies > 0 {
                expiredReplies -= 1
                return
            }
            guard let save = pending else { return }
            pending = nil
            let result: String
            switch reply {
            case "t": result = "Frame saved"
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
