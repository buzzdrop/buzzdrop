#!/usr/bin/env bash
# Regenerates static/icons/ from docs/brand/logo.svg (needs rsvg-convert and ImageMagick).
# Touch and manifest icons get the page's dark background: iOS fills transparency with
# black and new-tab tiles with white, neither of which suits the logo.
set -euo pipefail
cd "$(dirname "$0")/../.."
BG='#07080B'
out=static/icons
cp docs/brand/logo.svg "$out/icon.svg"
tile() { # size, logo size, file
  rsvg-convert -w "$2" -h "$2" docs/brand/logo.svg \
    | magick -size "$1x$1" "xc:$BG" - -gravity center -composite "$out/$3"
}
tile 180 140 apple-touch-icon.png
tile 192 150 icon-192.png
tile 512 400 icon-512.png
tile 512 360 icon-maskable-512.png
