// Non-activating macOS controls. Chrome owns capture; use only local mouse events.
import AppKit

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

final class Guide: NSView {
    let bar = makePanel(), cover = makePanel()
    let status = NSTextField(labelWithString: "REC")
    let help = NSTextField(labelWithString: "")
    let align = NSButton(title: "Redraw area", target: nil, action: nil)
    var size = [Int]()
    var monitor = false, tab = false, savingTime = false
    var started = 0.0, resumeClock = 0.0
    var area: NSRect?
    var start: NSPoint?, drag: NSRect?, hit: NSPoint?
    var pressed = 0.0
    var timer: Timer?
    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    func matchingScreens() -> [NSScreen] {
        let w = CGFloat(size[0]), h = CGFloat(size[1])
        return NSScreen.screens.filter {
            abs($0.frame.width * h - $0.frame.height * w) <= 8 * max(w, h)
        }
    }

    func moveBar(to screen: NSScreen) {
        let visible = screen.visibleFrame
        bar.setFrameOrigin(NSPoint(x: visible.maxX - bar.frame.width - 16, y: visible.minY + 16))
    }

    @objc func nextScreen() {
        let screens = matchingScreens()
        guard !screens.isEmpty else { return }
        let next = screens.firstIndex(where: { $0 == bar.screen }).map { ($0 + 1) % screens.count } ?? 0
        moveBar(to: screens[next])
        resumeClock = 0
        updateClock()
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

    func updateAlignment() {
        let matches = monitor ? matchingScreens().count : 0
        align.title = matches > 0 ? "Next display" : "Redraw area"
        align.target = self
        align.action = matches > 0 ? #selector(nextScreen) : #selector(reset)
        align.isHidden = matches == 1
        if let stack = bar.contentView as? NSStackView { bar.setContentSize(stack.fittingSize) }
    }

    func show(on screen: NSScreen) {
        let mark = NSButton(title: "Mark", target: self, action: #selector(arm))
        let time = NSButton(title: "Save time", target: self, action: #selector(saveTime))
        time.toolTip = "Save this moment and place the mark in replay"
        let screens = monitor ? matchingScreens() : []
        updateAlignment()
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
        moveBar(to: screens.contains(screen) ? screen : screens.first ?? screen)
        bar.isMovableByWindowBackground = true
        bar.orderFrontRegardless()
        cover.contentView = self
        cover.hasShadow = false
        help.font = .boldSystemFont(ofSize: 15)
        help.textColor = .white
        help.backgroundColor = .black
        help.drawsBackground = true
        addSubview(help)
    }

    func setTheme(_ theme: String) {
        let light = theme == "light"
        bar.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
        let ink = NSColor(calibratedRed: 0.06, green: 0.17, blue: 0.19, alpha: 1)
        status.textColor = light ? ink : .white
        bar.contentView?.layer?.backgroundColor = (light ? NSColor.white : ink).cgColor
    }

    override func hitTest(_ point: NSPoint) -> NSView? { self }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .crosshair) }

    func moveHelp(toTop: Bool) {
        let y = toTop ? 50 : bounds.height - 70
        help.setFrameOrigin(NSPoint(x: bounds.midX - help.frame.width / 2, y: y))
    }

    func prompt(_ text: String) {
        help.stringValue = "  \(text)   Click here to move help. Right-click to cancel.  "
        help.sizeToFit()
        moveHelp(toTop: (area?.midY ?? 0) >= bounds.midY)
        needsDisplay = true
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 15, repeats: false) { [weak self] _ in
            self?.closeGuide(self?.hit == nil ? "Timed out" : "Check Marks")
        }
    }

    func closeGuide(_ message: String) {
        timer?.invalidate()
        start = nil; drag = nil; hit = nil
        cover.orderOut(nil)
        feedback(message)
        bar.orderFrontRegardless()
    }

    func submit(_ at: Double, point: NSPoint? = nil) {
        var event: [String: Any] = ["output": "mac", "frame": size, "at": at]
        if let p = point, let box = area {
            event["x"] = (p.x - box.minX) / box.width
            event["y"] = (p.y - box.minY) / box.height
        }
        if let data = try? JSONSerialization.data(withJSONObject: event) {
            FileHandle.standardOutput.write(data + [10])
        }
    }

    @objc func saveTime() {
        guard !savingTime else { return }
        savingTime = true
        feedback("Saving…")
        submit(Date().timeIntervalSince1970 * 1000)
    }

    @objc func stopRecording(_ button: NSButton) {
        button.isEnabled = false
        feedback("Stopping…")
        FileHandle.standardOutput.write(Data("stop\n".utf8))
    }

    @objc func reset() { area = nil; arm() }

    @objc func arm() {
        guard !savingTime, let screen = bar.screen else { return }
        let automatic = monitor && !matchingScreens().isEmpty
        if automatic && !matchingScreens().contains(screen) {
            nextScreen()
            feedback("Check display")
            return
        }
        if cover.frame != screen.frame { area = nil }
        cover.setFrame(screen.frame, display: false)
        bar.orderOut(nil)
        cover.orderFrontRegardless()
        if automatic {
            area = bounds
            prompt("Click the target on this display.")
        } else {
            let dragHint = tab ? "Drag around the page, excluding the toolbar." : "Drag around the entire shared picture."
            prompt(area == nil ? dragHint : "Check the border, then click a target.")
        }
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
        if hit == nil { closeGuide("Cancelled") }
    }

    override func mouseDown(with event: NSEvent) {
        guard hit == nil else { return }
        let point = convert(event.locationInWindow, from: nil)
        if help.frame.contains(point) {
            moveHelp(toTop: help.frame.midY >= bounds.midY)
            return
        }
        start = point
        pressed = Date().timeIntervalSince1970 * 1000
    }

    override func mouseDragged(with event: NSEvent) {
        guard let a = start, area == nil else { return }
        let b = convert(event.locationInWindow, from: nil)
        drag = NSRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(b.x - a.x), height: abs(b.y - a.y))
        needsDisplay = true
    }

    override func mouseUp(with event: NSEvent) {
        guard let a = start else { return }
        defer { start = nil; drag = nil }
        guard let box = area else {
            mouseDragged(with: event)
            let w = CGFloat(size[0]), h = CGFloat(size[1])
            guard let rect = drag, min(rect.width, rect.height) >= 40,
                  abs(rect.width * h - rect.height * w) <= 8 * max(w, h) else {
                prompt("Shape differs. Drag around the full picture again.")
                return
            }
            area = rect
            prompt("Check the border, then click a target.")
            return
        }
        let b = convert(event.locationInWindow, from: nil)
        guard box.contains(a), max(abs(b.x - a.x), abs(b.y - a.y)) <= 6,
              Date().timeIntervalSince1970 * 1000 - pressed < 1000 else {
            prompt("Click once inside the border.")
            return
        }
        hit = a
        prompt("Saving mark…")
        submit(pressed, point: a)
    }

    func receive(_ message: [String: Any]) {
        if let theme = message["theme"] as? String {
            setTheme(theme)
        } else if let frame = message["frame"] as? [Int] {
            size = frame
            area = nil
            updateAlignment()
            closeGuide("Size changed")
        } else if let reply = message["reply"] as? String, savingTime {
            savingTime = false
            feedback(reply == "t" ? "Time saved" : "Check Marks")
        } else if let reply = message["reply"] as? String, hit != nil {
            timer?.invalidate()
            let result = reply == "p" ? "Mark saved" : reply == "t" ? "Time saved" : "Save unconfirmed. Check Marks."
            help.stringValue = "  \(result)  "
            help.sizeToFit()
            help.setFrameOrigin(NSPoint(x: bounds.midX - help.frame.width / 2, y: help.frame.minY))
            timer = Timer.scheduledTimer(withTimeInterval: 0.45, repeats: false) { [weak self] _ in
                self?.closeGuide(reply == "?" ? "Check Marks" : result)
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
guard let screen = NSScreen.main, let first = readLine(),
      let options = try JSONSerialization.jsonObject(with: Data(first.utf8)) as? [String: Any],
      let frame = options["frame"] as? [Int] else { exit(1) }
let guide = Guide(frame: .zero)
guide.size = frame
guide.started = (options["started"] as? Double ?? Date().timeIntervalSince1970 * 1000) / 1000
guide.tab = options["tab"] as? Bool == true
guide.monitor = options["monitor"] as? Bool == true
guide.show(on: screen)
FileHandle.standardOutput.write(Data("ready\n".utf8))
DispatchQueue.global().async {
    while let line = readLine(), let message = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] {
        DispatchQueue.main.async { guide.receive(message) }
    }
    DispatchQueue.main.async { app.terminate(nil) }
}
app.run()
