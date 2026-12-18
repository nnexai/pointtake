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
    guide.show(on: screen, native: true)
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
        // A display change may close the guide while handling mouseDown.
        let release = event(view, .leftMouseUp, end ?? point, count: count)
        view.mouseDown(with: event(view, .leftMouseDown, point, count: count))
        if let end = end { view.mouseDragged(with: event(view, .leftMouseDragged, end)) }
        view.mouseUp(with: release)
    }

    func cancel(_ view: GuideView) {
        view.rightMouseDown(with: event(view, .rightMouseDown, .zero))
    }

    func checkMark(_ x: Double, _ y: Double, at pressed: Double? = nil, strokes: Int = 0) throws {
        precondition(messages.count == 1 && messages[0].last == 10)
        let mark = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
        precondition(mark["output"] as? String == "mac" && mark["frame"] as? [Int] == guide.size)
        precondition(abs((mark["x"] as! Double) - x) < 0.00001)
        precondition(abs((mark["y"] as! Double) - y) < 0.00001)
        if strokes > 0 {
            let paths = mark["strokes"] as! [[[Double]]]
            precondition(paths.count == strokes && paths[0][0][2] == 0)
            let times = paths.flatMap { $0.map { $0[2] } }
            precondition(times == times.sorted())
        } else {
            precondition(mark["strokes"] == nil)
        }
        if let pressed = pressed { precondition(abs((mark["at"] as! Double) - pressed) < 0.001) }
    }

    func sample(_ rect: [Double]) {
        guide.receive(["sample": 1234, "size": [Int(rect[2]), Int(rect[3])], "rect": rect])
    }

    func confirm() {
        guide.receive(["reply": "p"])
        guide.timer?.fire()
        precondition(guide.status.stringValue == "Mark saved" && guide.views.isEmpty)
    }

    // Equal-sized displays at different origins and scales. The bar is on
    // the primary screen. Only the exact source may receive the annotation.
    let home = Display(id: 1, frame: NSRect(x: 0, y: 0, width: 1280, height: 720), scale: 1)
    let left = Display(id: 2, frame: NSRect(x: -1280, y: -120, width: 1280, height: 720), scale: 2)
    let below = Display(id: 3, frame: NSRect(x: 0, y: -720, width: 1280, height: 720), scale: 1)
    var layout = [home, left, below]
    guide.displays = { layout }
    let origin = guide.bar.frame.origin
    guide.receive(["sample": 8000, "size": [1280, 720], "level": 0.63])
    precondition(guide.level.doubleValue == 0.63)
    guide.receive(["sample": 16000, "size": [1280, 720], "level": 0.0, "quiet": true])
    precondition(guide.level.toolTip?.contains("quiet") == true)
    guide.receive(["arm": true])
    precondition(guide.views.isEmpty && messages.isEmpty) // no inferred display
    sample([-1280, 120, 1280, 720])
    press("Mark")
    precondition(guide.views.count == 3 && !guide.bar.isVisible)
    guide.receive(["ping": true])
    precondition(messages.removeFirst() == Data("pong\n".utf8))
    let shield = guide.views[0], retina = guide.views[1]
    precondition(shield.area == nil && guide.views[2].area == nil && retina.area == retina.bounds)
    let help = retina.help.frame
    click(retina, NSPoint(x: help.midX, y: help.midY))
    precondition(retina.help.frame != help)
    let a = NSPoint(x: 320, y: 540), b = NSPoint(x: 720, y: 420)
    click(shield, a)
    precondition(messages.isEmpty)
    retina.mouseDown(with: event(retina, .leftMouseDown, a))
    let first = guide.press!.at
    retina.mouseUp(with: event(retina, .leftMouseUp, NSPoint(x: 322, y: 541)))
    click(retina, b, count: 2)
    cancel(shield)
    try checkMark(0.25, 0.75, at: first)
    precondition(retina.hit == a && shield.hit == nil)
    confirm()
    precondition(guide.bar.isVisible && guide.bar.frame.origin == origin)

    // The title bar and origin belong to the shared window even when the
    // recording is scaled. The last point of a loop can equal the first.
    sample([80, 840, 960, 560])
    guide.receive(["arm": true])
    let window = guide.views[2]
    precondition(guide.views.filter { $0.area != nil }.count == 1)
    precondition(window.area == NSRect(x: 80, y: 120, width: 960, height: 560))
    click(window, NSPoint(x: 40, y: 540))
    precondition(messages.isEmpty)
    window.mouseDown(with: event(window, .leftMouseDown, a))
    let began = guide.press!.at
    window.mouseDragged(with: event(window, .leftMouseDragged, b))
    window.mouseUp(with: event(window, .leftMouseUp, a))
    let firstDelay = guide.delay!
    precondition(messages.isEmpty)
    click(window, a, to: b)
    click(window, b, to: NSPoint(x: 650, y: 370), count: 2)
    precondition(!firstDelay.isValid && messages.isEmpty)
    guide.delay!.fire()
    try checkMark(0.25, 0.75, at: began, strokes: 3)
    confirm()

    // A window can straddle displays. Use its unclipped source rectangle.
    sample([-400, 180, 800, 360])
    press("Mark")
    precondition(guide.views[0].area == NSRect(x: -400, y: 180, width: 800, height: 360))
    precondition(guide.views[1].area == NSRect(x: 880, y: 60, width: 800, height: 360))
    click(guide.views[0], NSPoint(x: 200, y: 360))
    try checkMark(0.75, 0.5)
    confirm()

    // A completed drawing survives a resize during debounce and a stop.
    sample([80, 840, 960, 560])
    press("Mark")
    click(guide.views[2], a, to: b)
    sample([100, 860, 680, 500])
    precondition(guide.views.isEmpty)
    try checkMark(0.25, 0.75, strokes: 1)
    press("Mark")
    precondition(guide.views.isEmpty)
    confirm()
    sample([80, 840, 960, 560])
    press("Mark")
    click(guide.views[2], a, to: b)
    guide.receive(["flush": true])
    precondition(messages.removeLast() == Data("flushed\n".utf8))
    try checkMark(0.25, 0.75, strokes: 1)
    confirm()

    press("Mark")
    let cancellable = guide.views[2]
    click(cancellable, a, to: b)
    cancel(cancellable)
    precondition(messages.isEmpty && guide.views.isEmpty && guide.delay == nil)
    press("Mark")
    guide.timer!.fire()
    precondition(guide.views.isEmpty && guide.status.stringValue == "Timed out")
    press("Mark")
    layout.removeLast()
    click(guide.views[2], a)
    precondition(guide.views.isEmpty && messages.isEmpty)
    guide.receive(["sample": 1250, "size": [1280, 720], "rect": NSNull()])
    guide.receive(["arm": true])
    precondition(guide.views.isEmpty && messages.isEmpty)

    press("Save frame")
    press("Save frame")
    let time = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Any]
    precondition(time["at"] != nil && time["x"] == nil && time["y"] == nil && messages.isEmpty)
    guide.timer!.fire()
    press("Save frame")
    messages.removeAll()
    guide.receive(["reply": "t"]) // late reply
    precondition(guide.status.stringValue == "Saving…")
    guide.receive(["reply": "t"])
    precondition(guide.status.stringValue == "Frame saved")

    // Linked tabs draw on the tab, never an AppKit copy of the page.
    guide.receive(["linked": true])
    press("Mark")
    precondition(guide.views.isEmpty && messages.removeFirst() == Data("{\"command\":\"arm\"}\n".utf8))
    guide.receive(["theme": "light"])
    precondition(guide.bar.appearance?.name == .aqua)
    press("Stop & save")
    precondition(messages == [Data("stop\n".utf8)])
}

try MainActor.assumeIsolated { try checkControls() }
print("AppKit source projection, point, multi-stroke drawing, cancellation and stop passed")
