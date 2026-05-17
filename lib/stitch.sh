#!/usr/bin/env bash
# stitch.sh
#
# Concatenate per-line wavs into a loudness-normalized episode MP3.
#
# Reads:
#   <episode_dir>/scene.json   — drives line order and pause_after_ms
#   <episode_dir>/segments/NNN_<speaker>.wav  — rendered output from render-scene.py
#
# Writes:
#   <episode_dir>/concat.txt   — ffmpeg concat manifest
#   <episode_dir>/segments/pad_NNN.wav  — silence pads (mono, 24 kHz)
#   <episode_dir>/episode.mp3  — final output (-16 LUFS, 128 kbps)
#
# Usage:
#   lib/stitch.sh episodes/<slug>/

set -euo pipefail

EPISODE_DIR="${1:?usage: stitch.sh <episode_dir>}"
SCENE="$EPISODE_DIR/scene.json"
SEGMENTS="$EPISODE_DIR/segments"
CONCAT="$EPISODE_DIR/concat.txt"
OUTPUT="$EPISODE_DIR/episode.mp3"

[ -f "$SCENE" ]    || { echo "missing: $SCENE" >&2;    exit 1; }
[ -d "$SEGMENTS" ] || { echo "missing: $SEGMENTS" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg not on PATH" >&2;  exit 1; }
command -v jq     >/dev/null || { echo "jq not on PATH" >&2;      exit 1; }
command -v awk    >/dev/null || { echo "awk not on PATH" >&2;     exit 1; }

# Build concat list: one wav per line, with a silence pad between.
> "$CONCAT"
missing=0
jq -r '.lines | to_entries[] | "\(.key) \(.value.speaker) \(.value.pause_after_ms // 250)"' "$SCENE" \
| while read -r idx speaker pause_ms; do
    seg=$(printf "%s/%03d_%s.wav" "$SEGMENTS" "$idx" "$speaker")
    if [ ! -f "$seg" ]; then
      echo "missing segment: $seg" >&2
      missing=$((missing + 1))
      continue
    fi
    echo "file '$(realpath "$seg")'" >> "$CONCAT"

    if [[ "$pause_ms" -gt 0 ]]; then
      pad="$SEGMENTS/pad_${idx}.wav"
      # awk over bc — bc emits ".400" for fractions <1, which ffmpeg rejects
      dur=$(awk -v ms="$pause_ms" 'BEGIN{printf "%.3f", ms/1000}')
      if [ ! -f "$pad" ]; then
        ffmpeg -y -nostdin -hide_banner -loglevel error \
               -f lavfi -i "anullsrc=r=24000:cl=mono" -t "$dur" \
               -ar 24000 -ac 1 "$pad" </dev/null
      fi
      echo "file '$(realpath "$pad")'" >> "$CONCAT"
    fi
done

# `missing` was incremented in a subshell (the | pipeline), so we re-verify
# concat.txt has at least one segment line.
if [ ! -s "$CONCAT" ]; then
  echo "concat list is empty — no segments rendered yet?" >&2
  exit 1
fi

# Concat + loudness-normalize to -16 LUFS (podcast standard).
# `loudnorm` is a one-pass approximation; good enough for personal use.
ffmpeg -y -nostdin -hide_banner -loglevel warning \
  -f concat -safe 0 -i "$CONCAT" \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11" \
  -b:a 128k -ar 44100 -ac 1 \
  "$OUTPUT"

echo "$OUTPUT"
