// vmt-apple-stt: on-device speech to text with Apple's SpeechAnalyzer (macOS 26+).
// Usage: vmt-apple-stt <audio file> <locale>
// Prints a JSON array of {"start", "end", "text"} (seconds) on stdout.
// While running, prints `vmt-progress <fraction>` lines (0...1) on stderr.
// Errors go to stderr with a non-zero exit code. Built by vmt/apple_stt.py.
import AVFoundation
import Foundation
import Speech

func fail(_ message: String, code: Int32) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(code)
}

@main
struct AppleSTT {
    static func main() async {
        let args = CommandLine.arguments
        guard args.count == 3 else { fail("usage: vmt-apple-stt <audio file> <locale>", code: 2) }
        let url = URL(fileURLWithPath: args[1])
        guard let locale = await SpeechTranscriber.supportedLocale(
            equivalentTo: Locale(identifier: args[2])
        ) else {
            fail("locale \(args[2]) is not supported by Apple speech recognition", code: 3)
        }
        do {
            let transcriber = SpeechTranscriber(
                locale: locale, transcriptionOptions: [], reportingOptions: [],
                attributeOptions: [.audioTimeRange]
            )
            if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                FileHandle.standardError.write("downloading speech model for \(locale.identifier)\n".data(using: .utf8)!)
                try await request.downloadAndInstall()
            }
            let file = try AVAudioFile(forReading: url)
            let duration = Double(file.length) / file.processingFormat.sampleRate
            let analyzer = SpeechAnalyzer(modules: [transcriber])
            let collector = Task { () -> [[String: Any]] in
                var out: [[String: Any]] = []
                for try await result in transcriber.results {
                    if duration > 0 {
                        let fraction = min(1.0, result.range.end.seconds / duration)
                        FileHandle.standardError.write("vmt-progress \(fraction)\n".data(using: .utf8)!)
                    }
                    out.append([
                        "start": result.range.start.seconds,
                        "end": result.range.end.seconds,
                        "text": String(result.text.characters),
                    ])
                }
                return out
            }
            if let last = try await analyzer.analyzeSequence(from: file) {
                try await analyzer.finalizeAndFinish(through: last)
            } else {
                await analyzer.cancelAndFinishNow()
            }
            let segments = try await collector.value
            FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: segments))
        } catch {
            fail("cannot transcribe \(url.path): \(error)", code: 1)
        }
    }
}
