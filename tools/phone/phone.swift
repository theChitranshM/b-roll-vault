// phone.swift: the iPhone's camera roll over USB, through ImageCaptureCore (built into macOS). Nothing to install on the phone.
//   phone list <out.json>     every photo and video: key, name, size, date, length, type
//   phone get <dir> <key...>  copies originals; the phone is untouched
//   phone_srv serve <dir>     the same program, kept open: runs the *.job files put in <dir> (get, delete)
// A delete job is refused unless it is approved, and even then only videos older than 61 days whose size is the ticked one can go.
import Foundation
import ImageCaptureCore

let args = CommandLine.arguments
guard args.count >= 3 else { print("usage: phone list <out.json> | get <dir> <keys> | serve <dir>"); exit(2) }
let mode = args[1]
var qroot = URL(fileURLWithPath: "/tmp")
var target = URL(fileURLWithPath: args[2])
let names = Set(args.dropFirst(3))   // keys: "<folder>__<name>" (iPhone names repeat across folders)
func key(_ f: ICCameraFile) -> String { (f.parentFolder?.name ?? "") + "__" + (f.name ?? "") }

// RULE (tests/phone_rule.py compiles this part on its own)
/// Only an old video whose size is the ticked one. A photo, a recent video, or a file with no date always stays.
func mayDelete(uti: String?, taken: Date?, size: Int, ticked: Int?, now: Date = Date()) -> Bool {
    guard uti == "public.movie", let t = taken, let want = ticked, size > 0 else { return false }
    return t < now.addingTimeInterval(-61 * 86400) && size == want
}
/// "<who>: <what they said>", written by the app when the owner confirms.
func approved(_ s: String?) -> Bool { s?.range(of: #"^[^:\s][^:]*: \S"#, options: .regularExpression) != nil }
// END RULE

final class Runner: NSObject, ICDeviceBrowserDelegate, ICCameraDeviceDelegate {
    let browser = ICDeviceBrowser()
    var camera: ICCameraDevice?
    var attempts = 0
    var onDone: () -> Void = { exit(0) }
    var allFiles: [ICCameraFile] = []

    func start() {
        browser.delegate = self
        browser.start()
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
            if self.camera == nil { fail("No iPhone found. Plug it in, unlock it, tap Trust.") }
        }
    }

    // MARK: browser
    func deviceBrowser(_ b: ICDeviceBrowser, didAdd device: ICDevice, moreComing: Bool) {
        guard camera == nil, let cam = device as? ICCameraDevice else { return }
        camera = cam
        cam.delegate = self
        log("Found \(cam.name ?? "device"), opening session…")
        cam.requestOpenSession()
    }
    func deviceBrowser(_ b: ICDeviceBrowser, didRemove device: ICDevice, moreGoing: Bool) {}

    // MARK: device
    func device(_ device: ICDevice, didOpenSessionWithError error: Error?) {
        if let e = error as NSError?, e.code == -9943, attempts < 15 {
            attempts += 1; log("locked (-9943), retry \(attempts)…")
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { device.requestOpenSession() }
            return
        }
        if let e = error as NSError? { log("code \(e.code) domain \(e.domain)"); fail("Open session failed: \(e.localizedDescription) (unlock the phone and tap Trust)") }
    }
    func didRemove(_ device: ICDevice) { fail("Phone disconnected.") }
    func device(_ device: ICDevice, didCloseSessionWithError error: Error?) {}

    func deviceDidBecomeReady(withCompleteContentCatalog device: ICCameraDevice) {
        let files = device.mediaFiles?.compactMap { $0 as? ICCameraFile } ?? []
        log("Catalog ready: \(files.count) items")
        // A locked iPhone shows an empty library. Never run jobs against it: exit so the supervisor retries.
        if files.isEmpty { fail("Library is empty: phone is probably locked. Unlock it and keep it unlocked.") }
        switch mode {
        case "list": list(files)
        case "get": get(files.filter { names.contains(key($0)) })
        case "serve": allFiles = files; serve()
        default: fail("unknown mode \(mode)")
        }
    }

    func list(_ files: [ICCameraFile]) {
        let iso = ISO8601DateFormatter()
        let rows: [[String: Any]] = files.map { f in
            ["key": key(f), "name": f.name ?? "", "orig": f.originalFilename ?? "", "uti": f.uti ?? "",
             "size": f.fileSize, "date": (f.creationDate ?? f.fileCreationDate).map { iso.string(from: $0) } ?? "",
             "duration": f.duration, "w": f.width, "h": f.height,
             "folder": f.parentFolder?.name ?? ""]
        }
        do {
            let data = try JSONSerialization.data(withJSONObject: rows, options: [.prettyPrinted, .sortedKeys])
            try data.write(to: target)
            log("Wrote \(rows.count) rows → \(target.path)"); exit(0)
        } catch { fail("write failed: \(error)") }
    }

    func get(_ files: [ICCameraFile]) {
        try? FileManager.default.createDirectory(at: target, withIntermediateDirectories: true)
        let skipP = qroot.appendingPathComponent("skip.txt"), curP = qroot.appendingPathComponent("current")
        let skip = Set(((try? String(contentsOf: skipP, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init))
        var queue = files.filter { !skip.contains(key($0)) }[...]
        func next() {
            guard let f = queue.popFirst() else { try? FileManager.default.removeItem(at: curP); log("Downloads done"); self.onDone(); return }
            if FileManager.default.fileExists(atPath: target.appendingPathComponent(key(f)).path) { log("have \(key(f))"); DispatchQueue.main.async { next() }; return }
            try? key(f).write(to: curP, atomically: true, encoding: .utf8)
            let opts: [ICDownloadOption: Any] = [.downloadsDirectoryURL: target, .saveAsFilename: key(f), .overwrite: true]
            f.requestDownload(options: opts) { name, err in
                if let e = err { log("FAILED \(f.name ?? ""): \(e.localizedDescription)") } else { log("got \(name ?? "")") }
                DispatchQueue.main.async { next() }
            }
        }
        next()
    }

    // serve: keep ONE session open (survives phone auto-lock) and run job files dropped in <dir>:
    //   <name>.job = {"mode":"get"|"delete","dir":"/abs/out","keys":[...]}  → renamed .running → .done
    //   a file named STOP ends the server.
    func serve() {
        let fm = FileManager.default
        let qdir = target
        qroot = qdir
        let curP = qdir.appendingPathComponent("current")
        if let c = try? String(contentsOf: curP, encoding: .utf8), !c.isEmpty {
            let sp = qdir.appendingPathComponent("skip.txt")
            let old = (try? String(contentsOf: sp, encoding: .utf8)) ?? ""
            try? (old + c + "\n").write(to: sp, atomically: true, encoding: .utf8)
            try? fm.removeItem(at: curP); log("SKIP (dropped connection last time): \(c)")
        }
        try? fm.createDirectory(at: qdir, withIntermediateDirectories: true)
        log("serving jobs from \(qdir.path)")
        func tick() {
            if fm.fileExists(atPath: qdir.appendingPathComponent("STOP").path) { log("STOP"); exit(0) }
            let jobs = ((try? fm.contentsOfDirectory(atPath: qdir.path)) ?? []).filter { $0.hasSuffix(".job") }.sorted()
            guard let j = jobs.first else { DispatchQueue.main.asyncAfter(deadline: .now() + 5) { tick() }; return }
            let jp = qdir.appendingPathComponent(j), rp = qdir.appendingPathComponent(j + ".running")
            try? fm.moveItem(at: jp, to: rp)
            guard let d = try? Data(contentsOf: rp), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  let m = o["mode"] as? String, let dir = o["dir"] as? String, let keys = o["keys"] as? [String] else {
                log("bad job \(j)"); try? fm.moveItem(at: rp, to: qdir.appendingPathComponent(j + ".bad")); tick(); return }
            let ks = Set(keys), sel = allFiles.filter { ks.contains(key($0)) }
            if sel.isEmpty && !keys.isEmpty {
                // Catalog not fully loaded (it happens right after unlocking): requeue the job and restart for a fresh catalog.
                try? fm.moveItem(at: rp, to: jp); fail("job \(j) matched 0 of \(keys.count) files: catalog incomplete, restarting")
            }
            log("job \(j): \(m) \(sel.count) files")
            onDone = { try? fm.moveItem(at: rp, to: qdir.appendingPathComponent(j + ".done")); DispatchQueue.main.async { tick() } }
            target = URL(fileURLWithPath: dir)
            if m == "delete" {
                // Permanent on the phone, so this checks for itself what the app has already checked.
                guard approved(o["approved"] as? String) else { log("delete job without an approval, refused"); onDone(); return }
                guard let expect = o["expect"] as? [String: Int] else { log("delete job without the ticked sizes, refused"); onDone(); return }
                // Keys can move to another file between listings, so the size must match too.
                let sel = sel.filter { mayDelete(uti: $0.uti, taken: $0.creationDate ?? $0.fileCreationDate, size: Int($0.fileSize), ticked: expect[key($0)]) }
                if sel.count < keys.count { log("REFUSED \(keys.count - sel.count): a photo, a recent video, or not the file that was ticked") }
                if sel.isEmpty { log("nothing left to delete"); onDone(); return }
                log("DELETE \(sel.count) of \(keys.count) listed files")
                let resP = URL(fileURLWithPath: dir).appendingPathComponent(j + ".result.json")
                camera?.requestDeleteFiles(sel, deleteFailed: { failed in
                    log("delete failed for \(failed.count)")
                    try? JSONSerialization.data(withJSONObject: ["failed": failed.values.compactMap { ($0 as? ICCameraFile).map { key($0) } }]).write(to: resP.appendingPathExtension("failed"))
                }, completion: { result, err in
                    if let e = err { log("delete error: \(e.localizedDescription)") }
                    log("delete complete")
                    try? JSONSerialization.data(withJSONObject: ["requested": sel.map { key($0) }, "error": err?.localizedDescription ?? ""]).write(to: resP)
                    self.onDone()
                })
            }
            else if m == "get" { get(sel) }
            else { log("unknown job \(m), skipped"); onDone() }
        }
        tick()
    }

    // MARK: required no-op delegate methods
    func cameraDevice(_ c: ICCameraDevice, didAdd items: [ICCameraItem]) {}
    func cameraDevice(_ c: ICCameraDevice, didRemove items: [ICCameraItem]) {}
    func cameraDevice(_ c: ICCameraDevice, didReceiveThumbnail t: CGImage?, for item: ICCameraItem, error: Error?) {}
    func cameraDevice(_ c: ICCameraDevice, didReceiveMetadata m: [AnyHashable: Any]?, for item: ICCameraItem, error: Error?) {}
    func cameraDevice(_ c: ICCameraDevice, didRenameItems items: [ICCameraItem]) {}
    func cameraDeviceDidChangeCapability(_ c: ICCameraDevice) {}
    func cameraDevice(_ c: ICCameraDevice, didReceivePTPEvent e: Data) {}
    func cameraDeviceDidRemoveAccessRestriction(_ d: ICDevice) {}
    func cameraDeviceDidEnableAccessRestriction(_ d: ICDevice) {}
}

func log(_ s: String) { FileHandle.standardError.write((s + "\n").data(using: .utf8)!) }
func fail(_ s: String) -> Never { log("ERROR: " + s); exit(1) }

let runner = Runner()
runner.start()
RunLoop.main.run()
