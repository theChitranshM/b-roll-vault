# B-roll Vault

**A private search engine for your life's photos and videos.** Type a feeling — *"late night coding"*, *"friends laughing"*,
*"sunset drive"* — and get every matching shot from years of footage in milliseconds. Built for creators who need the right
B-roll *now*, and for anyone who wants their camera roll back.

Everything runs on your Mac. No cloud AI, no account, no upload: Apple's on-device models see your photos, and nothing leaves
your machine. Works on a normal folder or a cloud-synced one (Google Drive / iCloud Drive / Dropbox for desktop) without
downloading your files.

## What it does

| | |
|---|---|
| **Search** | Plain English. Hybrid ranking: meaning (on-device sentence embeddings) + keywords (SQLite FTS5) + **text inside photos** (on-device OCR). Words like `2019`, `vertical`, `night`, `photos`, `me` become filters. ~40 ms over 9,000 items. |
| **Looks like this** | Visual similarity from Apple Vision feature prints: find every shot that *looks* like this one. |
| **Story** | Your life month by month, coloured by chapter. Click any month. **Arc builder**: put chapters in order, get the strongest shots of each, spread across time. **On this day**. **Life wall**: a full-screen, year-by-year wall of your photos (ready to screen-record). |
| **Script → B-roll** | Paste a script, one line per voice-over line. Every line gets matching shots, unused ones first, no repeats. Pick, then copy them into your editor's folder or copy a shot list. |
| **Bins** | Collections for edits in progress. |
| **Duplicates** | Near-identical shots grouped, so you keep the best. Nothing is ever deleted by Vault. |
| **Ingest** | Cards/folders → verified copy → on-device tagging → auto-file or one-click review queue. Learns from your clicks; shows how much AI it saved. |
| **Tidy** | Find what can safely leave your Mac (verified copies, exact duplicates), move to Trash with Undo. |
| **Map** | Every geotagged shot on a world map. |
| **Stats** | Totals, years, chapters, what you film most, light and time of day, biggest days. A shareable "my life in footage" dashboard. |
| **Item view** | Everything known about a shot (when, where, what Vision sees, text in it, people), play, like, bin, mark used, copy to editor, show in Finder, same-day strip. |

Keyboard: `/` search · arrows move · `Enter` open · `Esc` close · `Cmd`-click to select several.

## Install (macOS 13+)

```bash
git clone https://github.com/theChitranshM/b-roll-vault && cd b-roll-vault
./setup.sh          # creates config.json — set "library" to your folder
./setup.sh          # builds the index (thumbnails + on-device tags)
./vault             # opens http://localhost:8787
```

Needs Python 3 and the Xcode Command Line Tools (`xcode-select --install`). The only Python package is `numpy`.

## Configure (`config.json`)

| key | what |
|---|---|
| `name`, `tagline`, `accent` | white-label: app name, subtitle, accent colour |
| `library` | the folder to index (sub-folders become categories; year folders are recognised) |
| `exclude`, `skip_patterns` | folders and file-name patterns to ignore |
| `export_dir` | where "Copy to editor" puts files (default `~/Movies/Vault/<project>/`) |
| `chapters` | your story chapters: `name`, `color`, optional `match` (regex over what's in the shot) and `from`/`to` date windows |
| `examples` | the example searches shown under the box |
| `rules` | text rules for the auto-tagger: `[{"match": "receipt|invoice", "folder": "category/sub", "chapter": "optional", "idea": "optional"}]`. `match` is a case-insensitive regex run against the text read in the image (larger frames), Vision labels and the file name. A hit is confident, so the item files itself (shown as "Sorted by rule" in the AI meter); the rule also appears as a labelled `rule: …` suggestion in the queue |
| `synonyms` | your own words and what to also look for: `{"home town": "street temple market"}` |
| `ops` | your own scripts as buttons in the Library tab: `{"file-inbox": ["python3", "~/scripts/file_inbox.py"]}` |
| `adapters` | optional plug-ins that merge richer metadata you already have (see `adapters/`). `phone_pipeline` is the iPhone sync, see below |

## How it works

```
library folder ─► core/scan.py   files, folders → categories, dates (file name → Spotlight → modified time)
               ─► adapters/*     optional extra metadata (your own tags, captions, GPS)
               ─► thumbnails     QuickLook (cloud files stay online-only)
               ─► tools/vision   Apple Vision: labels, text in image, faces, look vector   (on-device)
               ─► tools/embed    Apple NaturalLanguage sentence embeddings               (on-device)
               ─► data/vault.db  SQLite + FTS5 · data/vectors.npy · data/look.npy · duplicates
server/vault.py  local HTTP server (127.0.0.1 only) ◄─► web/index.html (one page, no build step)
```

Rebuild any time from the **Library** tab or `python -m core.build` (`--no-thumbs`, `--no-vision` for a quick re-index).


## Bring in new footage with (almost) no AI — Ingest

Plug in a camera or SD card (or drop files in `00_INBOX`) and open the **Ingest** tab.

1. **Copy, verified.** Every new file is copied into the library inbox and checked byte-for-byte (size + md5). The source is only ever read.
   It pauses while the Mac is low on space, and remembers what it already imported, so a card is never copied twice.
2. **Read on-device.** Three frames per clip go through Apple Vision (what's in it, text in it, faces, look).
3. **Sorted by a model that learns from you.** A small model trained on the items you've already sorted predicts folder, category and chapter.
   Black or lens-covered clips are moved to `_unusable` (moved, never deleted).
4. **Filed or queued.** When it is confident it files the item (ID, year folder, added to search) by itself. Otherwise it goes to the
   **review queue** with its top-3 guesses: one click files it **and teaches the model**. Press *Learn from my choices* to retrain.
5. **The AI meter** shows how much was done without AI, and how accurate the tagger really is on items it never saw.

Honest numbers (one real library of about 9,000 items, tested on about 300 newer ones): broad category right 65%, the right exact folder in its top 3 for 58%.
It files by itself only above a confidence line: about half of new items at ~83% category accuracy. Folders are fuzzy by nature — the AI
taggers that built the first library put near-identical shots in the same subfolder only 49% of the time — so *search*, not folders, is the index.
`python -m core.autotag eval` re-measures this on your library any time.

## Phone sync (optional adapter)

Add this to `config.json` and restart the Vault. `setup.sh` has already built the Mac program that talks to the phone (`tools/phone/phone.swift`, Apple's ImageCaptureCore, nothing to install on the phone).

```json
"adapters": [{"type": "phone_pipeline"}]
```

Plug the iPhone in, unlock it, tap **Trust**, then press **Sync phone** in the **Phone** tab. It never starts by itself. Photos go to a `Phone Photos` folder next to your library (`photos_archive` changes that) and videos go to the library inbox. Each step shows how it went:
list the phone over USB → copy what is new (photos to the archive folder, videos to the library inbox, size-verified, then made online-only) → read and tag the new items on-device (no AI; unsure ones go to the review queue) → refresh search → update the list of old videos that could come off.

- **A sync only copies.** It never removes anything from the phone, the library or the Mac.
- **Old videos, only when you say so.** The Phone tab offers videos older than 2 months that have a same-size copy in the library. Photos, recent videos, Live/edited pairs, anything in an open edit (`in_use`, a JSON list of library ids or phone file names) and what you press *Keep* on all stay. Nothing is ticked for you. Removing checks every file again on a fresh listing, takes five first and proves they are gone before the rest. The phone program checks once more by itself: it refuses photos, videos from the last 61 days and any file whose size isn't the ticked one. **Removal over the cable is permanent: there is no Recently Deleted for it.** The cable can't see your favourites or drafts made on the phone.
- The page and its API answer only to this Mac's own page, so a website open in your browser can't press the button.
- **How far it is tested:** copying has run on one real iPhone. Removal has only run against a fake phone in the tests, so start with one video you don't need.
- Items the phone refuses over USB (error -9934) are listed with an **AirDrop these** button that opens the watch folder (`ingest.watch`, default `~/Downloads/AirDrop-phone`). Anything dropped there is copied, verified and tagged automatically.
- A locked phone stops the run with a plain message; nothing loops. **Stop** ends it after the current item. Press Sync again to resume (a second run copies nothing twice; it stops with a message if the Mac drops under 5 GB free).
- Backed-up photos are tagged and *copied* into the library; the archive copy is never moved.
- The list can be sorted by date taken (default) or by order added, and filtered to items added to the phone long after they were taken.

## Free up space safely — Tidy

The **Tidy** tab finds what can leave your Mac **without losing anything**, under rules learned the hard way:

- A file is offered only if a **byte-identical copy is in your library** (md5 verified), or it is an exact duplicate of another file (the keeper stays).
- *Apply* moves files into a dated folder in the Trash (`~/.Trash/vault-clean-<time>/`) with a manifest, so **Undo** puts every file back. Nothing is deleted.
- Nothing is pre-selected. Editor folders (e.g. `~/Movies`) get an in-use warning; system folders and `~/Library` are protected.
- It also shows where the space is, and (with the phone adapter) what could come off a phone: has a size-verified copy, not on your keep list,
  not recent edit footage, not half of a Live/edited pair. You review them in the Phone tab.

**Grouped review queue.** Queued items that look alike (look-vector cosine similarity, boosted when shot close in time; `ingest.group_sim`, default 0.8) share one card with a thumbnail strip, an item count and pooled top-3 suggestions (members' probabilities averaged). One pick files the whole group (`POST /api/queue/confirm-group {keys, folder}`) and teaches the model with every member; hover a thumbnail and press *only this one* to split it out. `POST /api/queue/rescore` re-scores what is waiting with the current model and rules.

Config: `ingest` (inbox, min_free_gb, id_prefix, auto_conf, group_sim, evict_cmd, watch) and `tidy` (roots, protect, min_mb); `ideas` maps your own content
ideas to keywords so new footage is tagged for them. Tests: `python -m unittest discover -s tests -p "test_*.py"` (request guard, no Mac needed), `python tests/smoke.py` (search/index), `python tests/e2e.py` (import → tag → file/queue → learn → tidy → undo) and `python tests/phone_rule.py` (what the phone program may delete), `python tests/vision_hang.py` (the text reader freezing), `python tests/heic.py` (iPhone photos) and `python tests/phone_sync.py` (fake phone: lock, copy, idempotent, stop/resume, AirDrop, nothing deleted).

## Privacy & safety

- Binds to `127.0.0.1` / `::1` only. No telemetry, no network calls except map tiles on the Map tab.
- Read-only on your library. Vault never moves, renames or deletes your files; "Copy to editor" copies.
- `data/` (index, thumbnails) and `config.json` are git-ignored.

## Make content with it

A 30-second screen-recorded reel, shot by shot:
1. **Stats**: your totals (moments, hours, years)
2. Type "late night coding" → instant wall. Then "friends laughing". Then "rainy night".
3. **Story** → the timeline lights up by chapter → **Play life wall**.
4. Paste the reel's own script into **Script → B-roll** → shots appear under every line → copy to the editor.

## License

MIT
