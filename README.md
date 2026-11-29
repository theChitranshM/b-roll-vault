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
| `adapters` | optional plug-ins that merge richer metadata you already have (see `adapters/`) |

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

## Privacy & safety

- Binds to `127.0.0.1` / `::1` only. No telemetry, no network calls except map tiles on the Map tab.
- Read-only on your library. Vault never moves, renames or deletes your files; "Copy to editor" copies.
- `data/` (index, thumbnails) and `config.json` are git-ignored.

## Make content with it

A 30-second screen-recorded reel, shot by shot:
1. **Stats**: "9,039 moments. 24.7 hours. Ten years."
2. Type "late night coding" → instant wall. Then "friends laughing". Then "robot".
3. **Story** → the timeline lights up by chapter → **Play life wall**.
4. Paste the reel's own script into **Script → B-roll** → shots appear under every line → copy to the editor.

## License

MIT
