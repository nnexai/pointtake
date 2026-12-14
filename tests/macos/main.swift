// Run in an isolated graphical session. Events go straight to our own view.
import AppKit

@MainActor
func checkControls() throws {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    guard let screen = NSScreen.main else { fatalError("A display is required") }
    let guide = Guide(frame: .zero)
    var messages = [Data]()
    guide.send = { messages.append($0) }
    guide.started = Date().timeIntervalSince1970
    guide.size = [1280, 720]
    guide.tab = true
    guide.show(on: screen)
    defer {
        guide.cover.orderOut(nil)
        guide.bar.orderOut(nil)
    }

    func press(_ title: String) {
        let stack = guide.bar.contentView as! NSStackView
        let button = stack.arrangedSubviews.compactMap { $0 as? NSButton }.first { $0.title == title }
        precondition(button?.isHidden == false && button?.isEnabled == true, title)
        button!.performClick(nil)
    }

    func event(_ type: NSEvent.EventType, _ point: NSPoint) -> NSEvent {
        NSEvent.mouseEvent(with: type, location: guide.convert(point, to: nil), modifierFlags: [],
                           timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: guide.cover.windowNumber,
                           context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!
    }

    func click(_ point: NSPoint, to end: NSPoint? = nil) {
        guide.mouseDown(with: event(.leftMouseDown, point))
        if let end = end { guide.mouseDragged(with: event(.leftMouseDragged, end)) }
        guide.mouseUp(with: event(.leftMouseUp, end ?? point))
    }

    press("Mark")
    precondition(guide.area == nil && guide.help.stringValue.contains("page"))
    click(NSPoint(x: 100, y: 140), to: NSPoint(x: 420, y: 320))
    precondition(guide.area == NSRect(x: 100, y: 140, width: 320, height: 180))
    let help = guide.help.frame
    click(NSPoint(x: help.midX, y: help.midY))
    precondition(guide.help.frame != help && messages.isEmpty)
    click(NSPoint(x: 180, y: 275))
    let mark = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
    precondition(mark["x"] as? Double == 0.25 && mark["y"] as? Double == 0.75)
    precondition(abs((mark["at"] as! Double) - guide.pressed) < 0.001)
    guide.receive(["reply": "p"])
    guide.timer?.fire()
    precondition(guide.status.stringValue == "Mark saved" && guide.hit == nil)

    press("Save time")
    press("Save time")
    let time = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
    precondition(time["at"] != nil && time["x"] == nil && time["y"] == nil && messages.isEmpty)
    guide.receive(["reply": "t"])
    precondition(guide.status.stringValue == "Time saved")

    guide.tab = false
    guide.monitor = true
    guide.receive(["frame": [Int(screen.frame.width), Int(screen.frame.height)]])
    precondition(guide.area == nil)
    press("Mark")
    precondition(guide.area == guide.bounds && guide.bounds.size == screen.frame.size)
    guide.rightMouseDown(with: event(.rightMouseDown, .zero))
    precondition(guide.status.stringValue == "Cancelled" && messages.isEmpty)
    press("Stop & save")
    precondition(messages == [Data("stop\n".utf8)])
}

// Swift's synchronous script entry point runs on the main thread.
try MainActor.assumeIsolated { try checkControls() }
print("AppKit alignment, marking, time, cancel and stop passed")
