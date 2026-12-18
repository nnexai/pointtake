// Run only for a user-requested window or display recording on macOS 15.2+.
// ScreenCaptureKit owns the shared source, microphone and original movie.
import AppKit
import AVFoundation
import ScreenCaptureKit

func send(_ message: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: message) {
        FileHandle.standardOutput.write(data + [10])
    }
}

// ScreenCaptureKit and Core Graphics use top-left screen points. This is the
// selected window ID from the picker, never a search by title, size or focus.
enum Source {
    case display(CGDirectDisplayID)
    case window(CGWindowID)

    func bounds() -> CGRect? {
        switch self {
        case .display(let id):
            return CGDisplayIsActive(id) != 0 ? CGDisplayBounds(id) : nil
        case .window(let id):
            guard let list = CGWindowListCopyWindowInfo(.optionIncludingWindow, id) as? [[String: Any]],
                  let item = list.first, item[kCGWindowIsOnscreen as String] as? Bool == true,
                  let box = item[kCGWindowBounds as String] as? [String: Any]
            else { return nil }
            return CGRect(dictionaryRepresentation: box as CFDictionary)
        }
    }
}

@available(macOS 15.2, *)
final class Recorder: NSObject, SCContentSharingPickerObserver, SCStreamDelegate,
                      SCStreamOutput, SCRecordingOutputDelegate, @unchecked Sendable {
    private let window: Bool
    private var stream: SCStream?
    private var movie: SCRecordingOutput?
    private var source: Source?
    private var frame = [Int]()
    private var timer: Timer?
    private var epoch = 0.0, origin = 0.0
    private var previousRect: CGRect?
    private var content: [CGFloat]?
    private var previousContent: [CGFloat]?
    private var previousPoint: CGPoint?
    private var previousTime = -1000
    private var level = 0.0
    private var stopping = false
    private var started = false

    init(window: Bool) { self.window = window }

    func choose() {
        let picker = SCContentSharingPicker.shared
        var settings = SCContentSharingPickerConfiguration()
        settings.allowedPickerModes = window ? .singleWindow : .singleDisplay
        settings.allowsChangingSelectedContent = false
        picker.defaultConfiguration = settings
        picker.add(self)
        picker.isActive = true
        picker.present(using: window ? .window : .display)
    }

    func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        DispatchQueue.main.async {
            if self.stream == nil { send(["cancelled": true]); exit(0) }
        }
    }

    func contentSharingPickerStartDidFailWithError(_ error: Error) {
        DispatchQueue.main.async { self.fail("Cannot open the macOS sharing picker.") }
    }

    func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter,
                              for stream: SCStream?) {
        guard stream == nil else { return }
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            DispatchQueue.main.async {
                guard granted else { self.fail("Allow microphone access in System Settings.") }
                if self.stream == nil && !self.stopping { self.begin(filter) }
            }
        }
    }

    private func begin(_ filter: SCContentFilter) {
        if window, filter.includedWindows.count == 1, let selected = filter.includedWindows.first {
            source = .window(selected.windowID)
        } else if !window, filter.includedDisplays.count == 1, let selected = filter.includedDisplays.first {
            source = .display(selected.displayID)
        } else {
            fail("Select a single window or display.")
        }
        let rect = filter.contentRect
        guard rect.width > 0 && rect.height > 0 else { fail("No visible source.") }
        let scale = min(CGFloat(filter.pointPixelScale), 1920 / rect.width, 1080 / rect.height)
        let config = SCStreamConfiguration()
        config.width = max(2, Int((rect.width * scale / 2).rounded()) * 2)
        config.height = max(2, Int((rect.height * scale / 2).rounded()) * 2)
        frame = [config.width, config.height]
        config.queueDepth = 5
        config.minimumFrameInterval = CMTime(value: 1, timescale: 15)
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        config.includeChildWindows = false
        config.scalesToFit = true
        config.preservesAspectRatio = true
        config.capturesAudio = false
        config.captureMicrophone = true

        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        self.stream = stream
        let output = SCRecordingOutputConfiguration()
        output.outputURL = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
            .appendingPathComponent("stream.mp4")
        output.outputFileType = .mp4
        output.videoCodecType = .h264
        let movie = SCRecordingOutput(configuration: output, delegate: self)
        self.movie = movie
        do {
            // Read only frame metadata from the same stream as the movie.
            // No second capture, copied pixels or preview on another display.
            try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: .main)
            try stream.addStreamOutput(self, type: .microphone, sampleHandlerQueue: .main)
            try stream.addRecordingOutput(movie)
        } catch { fail("Cannot open the microphone and recording file.") }
        stream.startCapture { error in
            if error != nil {
                DispatchQueue.main.async { self.fail("Check Screen & System Audio Recording permissions.") }
            }
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        if type == .screen {
            guard window, !stopping,
                  let frames = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                      as? [[SCStreamFrameInfo: Any]],
                  let frame = frames.first,
                  let status = frame[.status] as? Int, status == SCFrameStatus.complete.rawValue,
                  let value = frame[.contentRect] as? [String: Any],
                  let box = CGRect(dictionaryRepresentation: value as CFDictionary),
                  box.width > 0, box.height > 0 else { return }
            let scale = frame[.scaleFactor] as? CGFloat ?? 1
            content = [box.minX, box.minY, box.width, box.height, scale]
            if started && previousContent != content { self.sample() }
            return
        }
        guard type == .microphone, let description = sample.formatDescription,
              let format = CMAudioFormatDescriptionGetStreamBasicDescription(description)?.pointee,
              format.mFormatID == kAudioFormatLinearPCM,
              format.mFormatFlags & kAudioFormatFlagIsFloat != 0, format.mBitsPerChannel == 32,
              let data = sample.dataBuffer else { return }
        var length = 0
        var bytes: UnsafeMutablePointer<Int8>?
        guard CMBlockBufferGetDataPointer(data, atOffset: 0, lengthAtOffsetOut: &length,
                totalLengthOut: nil, dataPointerOut: &bytes) == kCMBlockBufferNoErr,
              let bytes = bytes else { return }
        let values = UnsafeRawPointer(bytes).assumingMemoryBound(to: Float.self)
        for i in stride(from: 0, to: length / 4, by: 8) {
            level = min(1, max(level, abs(Double(values[i])) * 2))
        }
    }

    func recordingOutputDidStartRecording(_ recordingOutput: SCRecordingOutput) {
        DispatchQueue.main.async {
            guard !self.stopping else { return }
            self.started = true
            let duration = recordingOutput.recordedDuration.seconds
            let elapsed = duration.isFinite ? max(0, duration) : 0
            self.epoch = Date().timeIntervalSince1970 - elapsed
            self.origin = ProcessInfo.processInfo.systemUptime - elapsed
            send(["started": Int((self.epoch * 1000).rounded()), "frame": self.frame])
            self.sample()
            self.timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { _ in
                self.sample()
            }
        }
    }

    private func sample() {
        let ms = Int(((ProcessInfo.processInfo.systemUptime - origin) * 1000).rounded())
        let rect = source?.bounds()
        let mouse = CGEvent(source: nil)?.location
        let point = mouse.flatMap { rect?.contains($0) == true ? $0 : nil }
        guard rect != previousRect || point != previousPoint || content != previousContent
            || ms - previousTime >= 250 else { return }
        previousTime = ms
        previousPoint = point
        previousRect = rect
        previousContent = content
        var packet: [String: Any] = ["ms": ms, "cursor": NSNull(), "level": level, "size": frame]
        level = 0
        if let box = rect, box.width > 0, box.height > 0 {
            if let content { packet["content"] = content }
            packet["rect"] = [box.minX, box.minY, box.width, box.height]
            packet["size"] = [Int(box.width.rounded()), Int(box.height.rounded())]
            if let p = point { packet["cursor"] = [p.x - box.minX, p.y - box.minY] }
        }
        send(packet)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        DispatchQueue.main.async {
            if !self.started { self.fail("Screen capture ended before recording started.") }
            self.finish()
        }
    }

    func recordingOutputDidFinishRecording(_ recordingOutput: SCRecordingOutput) {
        DispatchQueue.main.async { exit(0) }
    }

    func recordingOutput(_ recordingOutput: SCRecordingOutput, didFailWithError error: Error) {
        DispatchQueue.main.async { self.fail("The system could not finish writing the movie.") }
    }

    func finish() {
        guard !stopping else { return }
        stopping = true
        timer?.invalidate()
        guard let stream = stream else { exit(0) }
        // ScreenCaptureKit finishes the recording output asynchronously.
        stream.stopCapture { _ in }
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
            self.fail("Timed out while closing the movie. Check the saved recording.")
        }
    }

    private func fail(_ message: String) -> Never {
        send(["error": message])
        exit(1)
    }
}

if #available(macOS 15.2, *) {
    if CommandLine.arguments.last == "--check" { exit(0) }
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let recorder = Recorder(window: CommandLine.arguments.last == "window")
    FileHandle.standardInput.readabilityHandler = { _ in
        FileHandle.standardInput.readabilityHandler = nil
        DispatchQueue.main.async { recorder.finish() }
    }
    recorder.choose()
    app.run()
} else {
    exit(1)
}
