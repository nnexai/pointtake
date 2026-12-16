// Send a trusted start gesture only to the focused Pointtake Chrome window.
import AppKit

let front = NSWorkspace.shared.frontmostApplication
guard let app = front, app.bundleIdentifier == "com.google.Chrome", AXIsProcessTrusted() else {
    fputs("Focus Pointtake and allow Accessibility access.\n", stderr)
    exit(1)
}
let element = AXUIElementCreateApplication(app.processIdentifier)
var focused: CFTypeRef?
var title: CFTypeRef?
guard AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute as CFString, &focused) == .success,
      let focused = focused,
      CFGetTypeID(focused) == AXUIElementGetTypeID(),
      AXUIElementCopyAttributeValue((focused as! AXUIElement), kAXTitleAttribute as CFString, &title) == .success,
      let title = title as? String, title == "Pointtake" || title.hasPrefix("Pointtake - ") else {
    fputs("Focus the Pointtake window first.\n", stderr)
    exit(1)
}
for down in [true, false] {
    guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 90, keyDown: down) else { exit(1) }
    event.flags = [.maskControl, .maskAlternate, .maskShift]
    event.postToPid(app.processIdentifier)
}
