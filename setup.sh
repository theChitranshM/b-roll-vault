#!/bin/zsh
# One-time setup on macOS: Python venv with numpy, compile the on-device helpers, create config.json, build the index.
set -e
cd "$(dirname "$0")"
command -v swiftc >/dev/null || { echo "Needs Xcode Command Line Tools: xcode-select --install"; exit 1; }
command -v python3 >/dev/null || { echo "Needs Python 3"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
echo "Compiling on-device helpers…"
swiftc -O tools/embed.swift -o tools/embed
swiftc -O tools/vision.swift -o tools/vision
swiftc -O tools/phone/phone.swift -o tools/phone/phone && cp tools/phone/phone tools/phone/phone_srv   # one program, two names
swiftc -O tools/phone/evict.swift -o tools/phone/evict
if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "Created config.json — set \"library\" to your photos/videos folder, then run ./setup.sh again."; exit 0
fi
echo "Building the index (thumbnails + on-device tags; first run takes a while)…"
.venv/bin/python -m core.build
echo "Done. Start with ./vault"
