#!/usr/bin/env bash
# show-notes — build show-notes.md from an episode's scene.json.
#
# Pure jq transform — same input always produces the same markdown. Run as
# part of the script-gen flow (prosody-script wires this in automatically),
# or manually against any scene.json.
#
# Usage:
#   ./lib/show-notes.sh episodes/<slug>
#
# Writes:
#   episodes/<slug>/show-notes.md

set -euo pipefail

EP_DIR="${1:?usage: show-notes.sh <episode-dir>}"
SCENE="$EP_DIR/scene.json"
OUT="$EP_DIR/show-notes.md"

[ -f "$SCENE" ] || { echo "show-notes: no scene.json at $SCENE" >&2; exit 1; }

jq -r '
  . as $root |
  (reduce .cast[] as $c ({}; . + {($c.id): $c.name})) as $names |

  "# " + .title + "\n\n" +
  .description + "\n\n" +
  "## Cast\n\n" +
  ([.cast[] | "- **" + .name + "** — " + .description] | join("\n")) +
  "\n\n## Transcript\n\n" +
  ([.lines[] | "**" + ($names[.speaker] // .speaker) + ":** " + .transcript +
    (if ((.source_ids // []) | length) > 0
     then " [" + (.source_ids | join(",")) + "]"
     else "" end)
  ] | join("\n\n")) +
  "\n\n## Sources\n\n" +
  ([.sources[] | "- **[" + .id + "]** [" + .title + "](" + .url + ")" +
    (if .publisher then " — " + .publisher else "" end) +
    (if .accessed then " (accessed " + .accessed + ")" else "" end) +
    "\n  Key facts:\n" +
    ([.key_facts[] | "  - " + .] | join("\n"))
  ] | join("\n\n")) + "\n"
' "$SCENE" > "$OUT"

echo "show-notes: wrote $OUT" >&2
