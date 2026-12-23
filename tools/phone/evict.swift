// evict.swift: frees disk space for cloud files that are ALREADY uploaded (they stay in the cloud, online-only).
// Usage: evict <dir>   (recursive; skips anything not confirmed uploaded)
import Foundation
let root = URL(fileURLWithPath: CommandLine.arguments[1])
let keys: [URLResourceKey] = [.ubiquitousItemIsUploadedKey, .ubiquitousItemDownloadingStatusKey, .isRegularFileKey]
var freed = 0, skipped = 0, already = 0
let e = FileManager.default.enumerator(at: root, includingPropertiesForKeys: keys)!
for case let u as URL in e {
    guard let v = try? u.resourceValues(forKeys: Set(keys)), v.isRegularFile == true else { continue }
    guard v.ubiquitousItemIsUploaded == true else { skipped += 1; continue }
    if v.ubiquitousItemDownloadingStatus == .notDownloaded { already += 1; continue }
    do { try FileManager.default.evictUbiquitousItem(at: u); freed += 1 } catch { skipped += 1 }
}
print("evicted \(freed), already online-only \(already), skipped (not uploaded yet / failed) \(skipped)")
