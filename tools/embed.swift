// embed — on-device sentence embeddings (Apple NaturalLanguage, 512-d, no network).
// Reads one text per line on stdin, writes one line per input: space-separated floats (empty line if no vector).
// Long-running: the server keeps one process open and writes queries to it.
import Foundation
import NaturalLanguage

guard let emb = NLEmbedding.sentenceEmbedding(for: .english) else { FileHandle.standardError.write("no embedding\n".data(using: .utf8)!); exit(1) }
setvbuf(stdout, nil, _IOLBF, 0)
while let line = readLine() {
    let t = line.trimmingCharacters(in: .whitespaces)
    if let v = t.isEmpty ? nil : emb.vector(for: t) {
        print(v.map { String(format: "%.5f", $0) }.joined(separator: " "))
    } else {
        print("")
    }
}
