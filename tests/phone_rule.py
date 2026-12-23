"""What the phone program may delete, compiled from tools/phone/phone.swift itself. No phone is touched.
Usage: python tests/phone_rule.py"""
import os, subprocess, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(f'{ROOT}/tools/phone/phone.swift').read(); rule = src.split('// RULE', 1)[1].split('// END RULE')[0].split('\n', 1)[1]
main = 'import Foundation\n' + rule + """
let day = 86400.0, now = Date(), old = now.addingTimeInterval(-90 * day), new = now.addingTimeInterval(-60 * day)
func t(_ ok: Bool, _ what: String) { if !ok { print("FAILED: " + what); exit(1) } }
t(mayDelete(uti: "public.movie", taken: old, size: 5, ticked: 5, now: now), "an old ticked video can go")
t(!mayDelete(uti: "public.heic", taken: old, size: 5, ticked: 5, now: now), "a photo stays")
t(!mayDelete(uti: "public.movie", taken: new, size: 5, ticked: 5, now: now), "a recent video stays")
t(!mayDelete(uti: "public.movie", taken: old, size: 6, ticked: 5, now: now), "another size stays")
t(!mayDelete(uti: "public.movie", taken: old, size: 5, ticked: nil, now: now), "one that was not ticked stays")
t(!mayDelete(uti: "public.movie", taken: nil, size: 5, ticked: 5, now: now), "no date stays")
t(!mayDelete(uti: nil, taken: old, size: 0, ticked: 0, now: now), "unknown stays")
t(approved("owner: remove these 5"), "an approval counts")
for s in [nil, "", "owner", "owner:", ": yes", "owner: "] as [String?] { t(!approved(s), "not an approval: " + (s ?? "nothing")) }
print("PHONE RULE OK")
"""
with tempfile.TemporaryDirectory() as d:
    open(f'{d}/main.swift', 'w').write(main); subprocess.run(['swiftc', f'{d}/main.swift', '-o', f'{d}/t'], check=True); raise SystemExit(subprocess.run([f'{d}/t']).returncode)
