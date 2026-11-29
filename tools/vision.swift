// vision — on-device image understanding with Apple Vision (free, offline).
// Reads image paths on stdin (one per line). For each, writes one JSON line:
//   {"path":…, "labels":[["dog",0.92],…], "text":"…OCR…", "faces":N, "print":[…look vector…]}
// Labels: VNClassifyImageRequest (top 12, confidence ≥ 0.08). Text: VNRecognizeTextRequest (accurate).
// Look vector: VNGenerateImageFeaturePrintRequest (L2-normalised floats) for "looks like this" search and duplicate detection.
import Foundation
import Vision

setvbuf(stdout, nil, _IOLBF, 0)
func esc(_ s: String) -> String {
    let d = try! JSONSerialization.data(withJSONObject: [s]); let j = String(data: d, encoding: .utf8)!
    return String(j.dropFirst().dropLast())
}
while let line = readLine() {
    let path = line.trimmingCharacters(in: .whitespacesAndNewlines)
    if path.isEmpty { continue }
    let url = URL(fileURLWithPath: path)
    let handler = VNImageRequestHandler(url: url, options: [:])
    let classify = VNClassifyImageRequest()
    let ocr = VNRecognizeTextRequest(); ocr.recognitionLevel = .accurate; ocr.usesLanguageCorrection = true
    let faces = VNDetectFaceRectanglesRequest()
    let fprint = VNGenerateImageFeaturePrintRequest()
    do { try handler.perform([classify, ocr, faces, fprint]) } catch {
        print("{\"path\":\(esc(path)),\"error\":\(esc(error.localizedDescription))}"); continue
    }
    let labels = (classify.results ?? []).filter { $0.confidence >= 0.08 }.sorted { $0.confidence > $1.confidence }.prefix(12)
        .map { "[\(esc($0.identifier.replacingOccurrences(of: "_", with: " "))),\(String(format: "%.3f", $0.confidence))]" }.joined(separator: ",")
    let text = (ocr.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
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
