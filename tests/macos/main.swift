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
    guide.live = true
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
        precondition(abs((mark["x"] as! Double) - x) < 0.00001)
        precondition(abs((mark["y"] as! Double) - y) < 0.00001)
        if let pressed = pressed { precondition(abs((mark["at"] as! Double) - pressed) < 0.001) }
    }

    func request() throws -> Int {
        precondition(messages.count == 1)
        let event = try JSONSerialization.jsonObject(with: messages.removeFirst()) as! [String: Int]
        return event["preview"]!
    }

    // Create a local asymmetric image. It never comes from the desktop.
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1280, pixelsHigh: 720,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)!
    let context = NSGraphicsContext(bitmapImageRep: bitmap)!.cgContext
    context.setFillColor(NSColor.blue.cgColor)
    context.fill(CGRect(x: 0, y: 0, width: 1280, height: 720))
    context.setFillColor(NSColor.red.cgColor)
    context.fill(CGRect(x: 200, y: 80, width: 240, height: 200))
    let jpeg = bitmap.representation(using: .jpeg, properties: [:])!.base64EncodedString()

    func showPreview() throws -> GuideView {
        let view = guide.views.first { $0.preview }!
        precondition(view.area == nil && view.image == nil)
        let id = try request()
        click(view, NSPoint(x: 300, y: 250))
        precondition(messages.isEmpty)
        guide.receive(["preview": id, "jpeg": jpeg])
        precondition(view.area != nil && view.image != nil && view.help.stringValue.contains("live preview"))
        precondition(!view.help.frame.intersects(view.area!) && view.bounds.contains(view.area!))
        precondition(guide.views.filter { $0.area != nil }.count == 1)
        return view
    }

    func target(_ view: GuideView) -> NSPoint {
        let rect = view.area!
        return NSPoint(x: rect.minX + rect.width * 0.25, y: rect.minY + rect.height * 0.75)
    }

    // A shortcut arms the same guide as the Mark button without saving a cue.
    let a = NSPoint(x: 100, y: 140), b = NSPoint(x: 420, y: 320)
    guide.receive(["arm": true])
    let page = try showPreview()
    let destination = target(page)
    // Sample the rendered view at the actual press. AppKit's drawing and
    // mouse coordinates must agree even though this view is flipped.
    let patch = NSRect(x: destination.x - 3, y: destination.y - 3, width: 6, height: 6)
    let rendered = page.bitmapImageRepForCachingDisplay(in: patch)!
    page.cacheDisplay(in: patch, to: rendered)
    let pixel = rendered.colorAt(x: rendered.pixelsWide / 2, y: rendered.pixelsHigh / 2)!
        .usingColorSpace(.deviceRGB)!
    precondition(pixel.redComponent > 0.8 && pixel.blueComponent < 0.2)
    page.mouseDown(with: event(page, .leftMouseDown, destination))
    let pressed = guide.press!.at
    page.mouseUp(with: event(page, .leftMouseUp, NSPoint(x: destination.x + 2, y: destination.y - 1)))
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

    guide.live = false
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
    precondition(guide.views.count == 2 && !guide.bar.isVisible)
    let shield = guide.views[0], retina = guide.views[1]
    precondition(shield.area == nil && retina.area == NSRect(origin: .zero, size: left.frame.size))
    let help = retina.help.frame
    click(retina, NSPoint(x: help.midX, y: help.midY))
    precondition(retina.help.frame != help)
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

    // A nonmatching display gets one frame. A stale or wrong-size frame cannot arm it.
    guide.receive(["frame": [1000, 1000]])
    press("Mark")
    let old = try request()
    cancel(guide.views[1])
    press("Mark")
    let current = try request()
    guide.receive(["preview": old, "jpeg": jpeg])
    precondition(guide.views.allSatisfy { $0.area == nil })
    guide.receive(["preview": current, "jpeg": jpeg])
    precondition(guide.views.isEmpty && messages.isEmpty)

    guide.monitor = false
    guide.live = true
    guide.receive(["frame": [1280, 720]])
    press("Mark")
    let window = try showPreview()
    let shielded = guide.views.first { $0 !== window }!
    click(shielded, a)
    click(window, NSPoint(x: 2, y: 150))  // letterbox
    click(window, b, to: a)               // drags never mark
    precondition(messages.isEmpty)
    click(window, target(window))
    try checkMark(0.25, 0.75)
    guide.receive(["reply": "?"])
    guide.timer!.fire()
    precondition(guide.status.stringValue == "Check Marks")

    press("Mark")
    let cancellable = try showPreview()
    click(cancellable, NSPoint(x: cancellable.help.frame.midX, y: cancellable.help.frame.midY))
    precondition(guide.views.isEmpty && guide.status.stringValue == "Cancelled")
    press("Mark")
    _ = try showPreview()
    guide.timer!.fire()
    precondition(guide.views.isEmpty && guide.status.stringValue == "Timed out")

    // A changed scale invalidates a gesture even before a system notification.
    press("Mark")
    let stale = try showPreview()
    stale.mouseDown(with: event(stale, .leftMouseDown, target(stale)))
    let release = event(stale, .leftMouseUp, target(stale))
    layout[1] = Display(id: left.id, frame: left.frame, scale: 1)
    stale.mouseUp(with: release)
    precondition(guide.views.isEmpty && messages.isEmpty && guide.bar.isVisible)
    press("Mark")
    guide.end(stale, at: target(stale))
    _ = try showPreview()
    guide.screensChanged()  // reconnect with identical geometry
    press("Mark")
    let late = try request()
    guide.receive(["frame": [1920, 1080]])
    guide.receive(["preview": late, "jpeg": jpeg])
    precondition(guide.views.isEmpty && guide.status.stringValue == "Size changed")

    // Resizing mid-save closes every panel without freeing the pending reply.
    guide.receive(["frame": [1280, 720]])
    press("Mark")
    let saving = try showPreview()
    click(saving, target(saving))
    try checkMark(0.25, 0.75)
    guide.receive(["frame": [1280, 720]])
    press("Mark")
    precondition(guide.views.isEmpty)
    guide.receive(["reply": "p"])
    precondition(guide.status.stringValue == "Mark saved")
    press("Mark")
    let delayed = try showPreview()
    click(delayed, target(delayed))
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
print("AppKit multi-display marking, preview, acknowledgements, timeout, time and stop passed")
