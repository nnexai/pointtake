// Exchange one message per line with the recorder. EOF closes all panels.
import AppKit

try MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    guard let screen = NSScreen.main, let first = readLine(),
          let options = try JSONSerialization.jsonObject(with: Data(first.utf8)) as? [String: Any],
          let frame = options["frame"] as? [Int] else { exit(1) }
    let guide = Guide()
    guide.size = frame
    guide.started = (options["started"] as? Double ?? Date().timeIntervalSince1970 * 1000) / 1000
    guide.live = options["live"] as? Bool == true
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
}
