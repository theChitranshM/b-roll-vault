// vision — on-device image understanding with Apple Vision (free, offline).
// Reads image paths on stdin (one per line). For each, writes one JSON line:
//   {"path":…, "labels":[["dog",0.92],…], "text":"…OCR…", "faces":N, "print":[…look vector…]}
// Labels: VNClassifyImageRequest (top 12, confidence ≥ 0.08). Text: VNRecognizeTextRequest (accurate).
// Look vector: VNGenerateImageFeaturePrintRequest (L2-normalised floats) for "looks like this" search and duplicate detection.
import Foundation
import Vision

setvbuf(stdout, nil, _IOLBF, 0)
setvbuf(stdin, nil, _IONBF, 0)   // nothing read ahead, so a restart (below) loses no paths
func esc(_ s: String) -> String {
    let d = try! JSONSerialization.data(withJSONObject: [s]); let j = String(data: d, encoding: .utf8)!
    return String(j.dropFirst().dropLast())
}
// The accurate text reader can hang for good inside macOS (seen Dec 23 2026: it waited on the Neural Engine while everything else
// answered in 0.3 s). It then holds a lock the fast reader needs too, so there is no way on inside this process. Past the time limit
// the program starts itself again in place, with the fast reader, and redoes the same picture.
let ocr = ProcessInfo.processInfo.environment["VAULT_OCR"], frozen = NSTemporaryDirectory() + "vault-ocr-frozen"
let frozeAt = (try? FileManager.default.attributesOfItem(atPath: frozen))?[.modificationDate] as? Date   // a freeze is remembered for an hour
var accurate = ocr != "fast" && (ocr != nil || frozeAt.map { $0.timeIntervalSinceNow < -3600 } ?? true), firstRead = true
let lock = NSLock()   // VAULT_OCR=hang acts out the freeze, for tests/vision_hang.py
func readText(_ url: URL) -> String {
    func words(_ r: VNRecognizeTextRequest) -> String { (r.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ") }
    if accurate {
        let r = VNRecognizeTextRequest(); r.recognitionLevel = .accurate; r.usesLanguageCorrection = true
        let done = DispatchSemaphore(value: 0)
        Thread.detachNewThread { if ocr == "hang" { lock.lock(); sleep(9999) }; try? VNImageRequestHandler(url: url, options: [:]).perform([r]); done.signal() }
        if done.wait(timeout: .now() + (firstRead ? 15 : 10)) == .success { firstRead = false; return words(r) }
        FileHandle.standardError.write("vision: the accurate text reader didn't answer, using the fast one\n".data(using: .utf8)!)
        if ocr == nil { try? Data().write(to: URL(fileURLWithPath: frozen)) }
        setenv("VAULT_OCR", "fast", 1); setenv("VAULT_REDO", url.path, 1)
        var argv: [UnsafeMutablePointer<CChar>?] = [strdup(CommandLine.arguments[0]), nil]
        execv(Bundle.main.executablePath ?? CommandLine.arguments[0], &argv)
        exit(1)   // only when the restart itself failed
    }
    lock.lock(); defer { lock.unlock() }
    let r = VNRecognizeTextRequest(); r.recognitionLevel = .fast
    try? VNImageRequestHandler(url: url, options: [:]).perform([r]); return words(r)
}
var redo = ProcessInfo.processInfo.environment["VAULT_REDO"]; unsetenv("VAULT_REDO")
while let line = redo ?? readLine() {
    redo = nil
    let path = line.trimmingCharacters(in: .whitespacesAndNewlines)
    if path.isEmpty { continue }
    let url = URL(fileURLWithPath: path)
    let handler = VNImageRequestHandler(url: url, options: [:])
    let classify = VNClassifyImageRequest()
    let faces = VNDetectFaceRectanglesRequest()
    let fprint = VNGenerateImageFeaturePrintRequest()
    do { try handler.perform([classify, faces, fprint]) } catch {
        print("{\"path\":\(esc(path)),\"error\":\(esc(error.localizedDescription))}"); continue
    }
    let labels = (classify.results ?? []).filter { $0.confidence >= 0.08 }.sorted { $0.confidence > $1.confidence }.prefix(12)
        .map { "[\(esc($0.identifier.replacingOccurrences(of: "_", with: " "))),\(String(format: "%.3f", $0.confidence))]" }.joined(separator: ",")
    let text = readText(url)
    var vec = "[]"
    if let fp = fprint.results?.first {
        var floats = [Float](repeating: 0, count: fp.elementCount)
        fp.data.withUnsafeBytes { raw in
            if fp.elementType == .float { for i in 0..<fp.elementCount { floats[i] = raw.load(fromByteOffset: i * 4, as: Float.self) } }
            else if fp.elementType == .double { for i in 0..<fp.elementCount { floats[i] = Float(raw.load(fromByteOffset: i * 8, as: Double.self)) } }
        }
        let n = sqrt(floats.reduce(0) { $0 + $1 * $1 }); if n > 0 { floats = floats.map { $0 / n } }
        vec = "[" + floats.map { String(format: "%.4f", $0) }.joined(separator: ",") + "]"
    }
    print("{\"path\":\(esc(path)),\"labels\":[\(labels)],\"text\":\(esc(text)),\"faces\":\((faces.results ?? []).count),\"print\":\(vec)}")
}
exit(0)   // never wait for a reader that hangs
