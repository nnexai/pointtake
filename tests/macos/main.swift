// Run in an isolated graphical session. Events go straight to our own views.
import AppKit

@MainActor
func checkControls() throws {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    guard let screen = NSScreen.main else { fatalError("A display is required") }
    let guide = Guide()
    var messages = [Data]()
    guide.send = { messages.append($0) }
    guide.started = Date().timeIntervalSince1970
    guide.size = [1280, 720]
    guide.tab = true
    guide.show(on: screen)
    defer {
        guide.closeGuide("")
        guide.bar.orderOut(nil)
    }

    func press(_ title: String) {
        let stack = guide.bar.contentView as! NSStackView
        let button = stack.arrangedSubviews.compactMap { $0 as? NSButton }.first { $0.title == title }
        precondition(button?.isHidden == false && button?.isEnabled == true, title)
        button!.performClick(nil)
    }

    func event(_ view: GuideView, _ type: NSEvent.EventType, _ point: NSPoint, count: Int = 1) -> NSEvent {
        NSEvent.mouseEvent(with: type, location: view.convert(point, to: nil), modifierFlags: [],
                           timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: view.window!.windowNumber,
                           context: nil, eventNumber: 1, clickCount: count, pressure: 1)!
    }

    func click(_ view: GuideView, _ point: NSPoint, to end: NSPoint? = nil, count: Int = 1) {
        view.mouseDown(with: event(view, .leftMouseDown, point, count: count))
        if let end = end { view.mouseDragged(with: event(view, .leftMouseDragged, end)) }
        view.mouseUp(with: event(view, .leftMouseUp, end ?? point, count: count))
    }

    func cancel(_ view: GuideView) {
        view.rightMouseDown(with: event(view, .rightMouseDown, .zero))
    }

    func checkMark(_ x: Double, _ y: Double, at pressed: Double? = nil) throws {
        precondition(messages.count == 1 && messages[0].last == 10)
        let mark = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
        precondition(mark["output"] as? String == "mac" && mark["frame"] as? [Int] == guide.size)
        precondition(mark["x"] as? Double == x && mark["y"] as? Double == y)
        if let pressed = pressed { precondition(abs((mark["at"] as! Double) - pressed) < 0.001) }
    }

    // Exercise the real NSScreen path first, including press (not release) coordinates.
    let a = NSPoint(x: 100, y: 140), b = NSPoint(x: 420, y: 320)
    let rect = NSRect(x: 100, y: 140, width: 320, height: 180)
    let target = NSPoint(x: 180, y: 275)
    press("Mark")
    let page = guide.views.first!
    precondition(page.area == nil && page.help.stringValue.contains("page"))
    click(page, a, to: b)
    precondition(page.area == rect)
    let help = page.help.frame
    click(page, NSPoint(x: help.midX, y: help.midY))
    precondition(page.help.frame != help && messages.isEmpty)
    page.mouseDown(with: event(page, .leftMouseDown, target))
    let pressed = guide.press!.at
    page.mouseUp(with: event(page, .leftMouseUp, NSPoint(x: 182, y: 274)))
    try checkMark(0.25, 0.75, at: pressed)
    guide.receive(["reply": "p"])
    guide.timer!.fire()
    precondition(guide.status.stringValue == "Mark saved" && guide.views.isEmpty)

    press("Save time")
    press("Save time")
    let time = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
    precondition(time["at"] != nil && time["x"] == nil && time["y"] == nil && messages.isEmpty)
    guide.receive(["reply": "t"])
    precondition(guide.status.stringValue == "Time saved")

    guide.tab = false
    guide.monitor = true
    guide.receive(["frame": [Int(screen.frame.width), Int(screen.frame.height)]])
    press("Mark")
    let full = guide.views.first { $0.screen.frame == screen.frame }!
    precondition(full.area == full.bounds && full.bounds.size == screen.frame.size)
    cancel(full)
    precondition(guide.status.stringValue == "Cancelled" && messages.isEmpty)

    // Synthetic screens use real panels, even with one physical CI display.
    let home = Display(id: 1, frame: NSRect(x: 0, y: 0, width: 1024, height: 768), scale: 1)
    let left = Display(id: 2, frame: NSRect(x: -960, y: -120, width: 960, height: 540), scale: 2)
    let below = Display(id: 3, frame: NSRect(x: 0, y: -720, width: 1280, height: 720), scale: 1)
    var layout = [home, left]
    guide.displays = { layout }
    guide.bar.setFrameOrigin(NSPoint(x: screen.visibleFrame.minX + 30, y: screen.visibleFrame.minY + 40))
    let barOrigin = guide.bar.frame.origin
    guide.receive(["frame": [1920, 1080]])
    press("Mark")
    precondition(guide.views.count == 2 && !guide.bar.isVisible && guide.align.isHidden)
    let shield = guide.views[0], retina = guide.views[1]
    precondition(shield.area == nil && retina.area == NSRect(origin: .zero, size: left.frame.size))
    click(shield, a)
    click(retina, a, count: 2)
    click(retina, a, to: b)
    retina.mouseDown(with: event(retina, .leftMouseDown, a))
    retina.mouseDragged(with: event(retina, .leftMouseDragged, b))
    retina.mouseUp(with: event(retina, .leftMouseUp, a))
    precondition(messages.isEmpty)
    click(retina, NSPoint(x: 240, y: 405))
    click(retina, b)
    cancel(shield)
    guide.saveTime()
    try checkMark(0.25, 0.75)
    precondition(retina.hit != nil && shield.hit == nil && guide.views.count == 2)
    guide.receive(["reply": "p"])
    click(retina, b)
    guide.timer!.fire()
    precondition(guide.bar.isVisible && guide.bar.frame.origin == barOrigin && messages.isEmpty)

    layout.append(below)
    press("Mark")
    let second = guide.views[1], third = guide.views[2]
    precondition(second.area == second.bounds && third.area == third.bounds)
    precondition(second.help.stringValue.contains("Several") && third.help.stringValue.contains("Chrome"))
    second.mouseDown(with: event(second, .leftMouseDown, a))
    third.mouseUp(with: event(third, .leftMouseUp, a))
    precondition(messages.isEmpty)
    click(third, NSPoint(x: 960, y: 180))
    click(second, a)
    try checkMark(0.75, 0.25)
    guide.receive(["reply": "t"])
    guide.timer!.fire()
    precondition(guide.status.stringValue == "Time saved" && guide.bar.frame.origin == barOrigin)

    // No aspect match falls back to drawing, as do shared windows and tabs.
    guide.receive(["frame": [1000, 1000]])
    press("Mark")
    precondition(guide.views.allSatisfy { $0.area == nil })
    click(guide.views[1], a, to: NSPoint(x: 300, y: 340))
    precondition(guide.views[1].area?.width == 200)
    cancel(guide.views[2])
    precondition(guide.views.isEmpty && messages.isEmpty)

    guide.monitor = false
    guide.receive(["frame": [1280, 720]])
    press("Mark")
    let window = guide.views[1], moved = guide.views[2]
    precondition(window.help.stringValue.contains("entire"))
    click(window, a, to: NSPoint(x: -220, y: 320)) // same aspect, off display
    click(window, a, to: NSPoint(x: 300, y: 340)) // wrong aspect
    precondition(window.area == nil)
    click(window, b, to: a)
    click(window, NSPoint(x: 90, y: 150))
    precondition(window.area == rect && messages.isEmpty)
    click(moved, a, to: b)
    precondition(window.area == nil && moved.area == rect)
    click(window, target)
    precondition(messages.isEmpty)
    click(moved, target)
    try checkMark(0.25, 0.75)
    guide.receive(["reply": "?"])
    guide.timer!.fire()
    precondition(guide.status.stringValue == "Check Marks")
    press("Mark")
    precondition(guide.views[1].area == nil && guide.views[2].area == rect)
    click(guide.views[2], target, to: NSPoint(x: 500, y: 455))
    precondition(guide.views[2].area?.origin == target && messages.isEmpty)
    cancel(guide.views[0])
    press("Redraw area")
    precondition(guide.views.allSatisfy { $0.area == nil })
    click(guide.views[1], a, to: b)
    guide.timer!.fire()
    precondition(guide.views.isEmpty && guide.status.stringValue == "Timed out")

    // A changed scale invalidates alignment even before a system notification.
    layout[1] = Display(id: left.id, frame: left.frame, scale: 1)
    press("Mark")
    precondition(guide.views.allSatisfy { $0.area == nil })
    let stale = guide.views[1]
    click(stale, a, to: b)
    stale.mouseDown(with: event(stale, .leftMouseDown, target))
    let release = event(stale, .leftMouseUp, target)
    layout.remove(at: 1)
    stale.mouseUp(with: release)
    precondition(guide.views.isEmpty && messages.isEmpty && guide.bar.isVisible)
    layout.insert(left, at: 1)
    press("Mark")
    guide.end(stale, at: target)
    precondition(guide.views.allSatisfy { $0.area == nil } && messages.isEmpty)
    click(guide.views[1], a, to: b)
    guide.screensChanged() // reconnect with identical geometry
    press("Mark")
    precondition(guide.views.allSatisfy { $0.area == nil })
    click(guide.views[2], a, to: b)
    guide.receive(["frame": [1920, 1080]])
    precondition(guide.views.isEmpty && guide.status.stringValue == "Size changed")
    press("Mark")
    precondition(guide.views.allSatisfy { $0.area == nil })

    // Resizing mid-save closes every panel without freeing the pending reply.
    click(guide.views[1], a, to: b)
    click(guide.views[1], target)
    try checkMark(0.25, 0.75)
    guide.receive(["frame": [1280, 720]])
    press("Mark")
    precondition(guide.views.isEmpty)
    guide.receive(["reply": "p"])
    precondition(guide.status.stringValue == "Mark saved")
    press("Mark")
    click(guide.views[1], a, to: b)
    click(guide.views[1], target)
    try checkMark(0.25, 0.75)
    guide.timer!.fire()
    precondition(guide.views.isEmpty && guide.status.stringValue == "Check Marks")
    press("Save time")
    precondition(messages.count == 1)
    messages.removeAll()
    guide.receive(["reply": "p"]) // late reply for the previous mark
    precondition(guide.status.stringValue == "Saving…")
    guide.receive(["reply": "t"])
    precondition(guide.status.stringValue == "Time saved" && guide.bar.frame.origin == barOrigin)
    guide.receive(["theme": "light"])
    precondition(guide.bar.appearance?.name == .aqua)
    press("Stop & save")
    precondition(messages == [Data("stop\n".utf8)])
}

try MainActor.assumeIsolated { try checkControls() }
print("AppKit multi-display marking, alignment, acknowledgements, timeout, time and stop passed")
