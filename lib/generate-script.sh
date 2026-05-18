#!/usr/bin/env bash
# generate-script — orchestrate one claude -p script-gen call.
#
# Takes a topic description and an episode directory; produces a validated,
# lint-clean scene.json inside that directory.
#
# Usage:
#   ./lib/generate-script.sh "<topic>" <episode-dir>
#
# Env:
#   PROSODY_BUDGET    USD cap for the claude -p call (default: 3)
#   CAST              comma-separated cast IDs to force-include
#   PROSODY_MODEL     model alias to pass to claude -p (default: opus)
#   REPORT_PATH       path to a pre-written research report (markdown).
#                     When set, switches to "report mode": uses
#                     research-report-mode.md as the system prompt,
#                     inlines the report in the user message, and
#                     drops WebFetch/Read from the tool surface.
#
# Exit codes:
#   0   scene written, validated, lint-clean
#   1   any pre-flight or post-flight check failed; partials left in place

set -euo pipefail

DESC="${1:?usage: generate-script.sh <topic-description> <episode-dir>}"
EP_DIR="${2:?usage: generate-script.sh <topic-description> <episode-dir>}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$EP_DIR"

# 1. Pick the cast (CAST env var overrides)
if [[ -n "${CAST:-}" ]]; then
  python3 "$REPO/lib/cast-from-topic.py" "$DESC" --explicit "$CAST" \
    > "$EP_DIR/cast.json"
else
  python3 "$REPO/lib/cast-from-topic.py" "$DESC" \
    > "$EP_DIR/cast.json"
fi

# 2. Build the system prompt. In report mode swap the research scaffold
#    for the report-mode variant; the dramabox-format rules stay.
if [[ -n "${REPORT_PATH:-}" ]]; then
  RESEARCH_PROMPT="$(cat "$REPO/prompts/research-report-mode.md")"
  ALLOWED_TOOLS="WebSearch"
else
  RESEARCH_PROMPT="$(cat "$REPO/prompts/research-prefix.md")"
  ALLOWED_TOOLS="WebSearch,WebFetch,Read"
fi

SYSTEM_PROMPT="$(cat "$REPO/prompts/dramabox-format.md")
---
$RESEARCH_PROMPT"

# 3. User message: topic + concrete cast for this episode. In report mode
#    the report itself is inlined so claude doesn't need Read.
USER_MSG="TOPIC: $DESC

CAST FOR THIS EPISODE:
$(cat "$EP_DIR/cast.json")"

if [[ -n "${REPORT_PATH:-}" ]]; then
  USER_MSG="$USER_MSG

RESEARCH REPORT:
$(cat "$REPORT_PATH")"
fi

# 4. Compact schema onto a single line
SCHEMA="$(jq -c '.' "$REPO/schemas/scene.schema.json")"

# 5. Cost cap
BUDGET="${PROSODY_BUDGET:-3}"
MODEL="${PROSODY_MODEL:-opus}"

echo "generate-script: budget=\$$BUDGET model=$MODEL" >&2
if [[ -n "${REPORT_PATH:-}" ]]; then
  echo "generate-script: report mode (using $REPORT_PATH)" >&2
fi
echo "generate-script: invoking claude -p (this typically takes 5-20 min)" >&2

# 6. Invoke claude -p. --output-format json wraps the structured result
#    in a top-level object; .result is the string we want.
#
# --tools is the actual tool-availability filter (--allowedTools only gates
# permissions, which bypassPermissions skips). Without --tools, Claude can
# reach Write/Edit/Bash and may try to save scene.json to disk rather than
# returning it as structured output.
RAW="$EP_DIR/claude-raw.json"
claude -p \
  --model "$MODEL" \
  --append-system-prompt "$SYSTEM_PROMPT" \
  --output-format json \
  --json-schema "$SCHEMA" \
  --tools "$ALLOWED_TOOLS" \
  --disallowedTools "Write,Edit,NotebookEdit,Bash" \
  --permission-mode bypassPermissions \
  --max-budget-usd "$BUDGET" \
  "$USER_MSG" \
  > "$RAW"

# 7. Extract the structured scene. Claude's --output-format json wraps the
#    result in different shapes across versions; try the known locations
#    and fall back to the whole document if it itself parses as scene.
if jq -e 'has("result")' "$RAW" > /dev/null; then
  # .result may be a JSON-encoded string or an already-parsed object.
  jq -r '
    if (.result | type) == "string" then .result else (.result | tojson) end
  ' "$RAW" > "$EP_DIR/scene.json.tmp"
elif jq -e 'has("structured_output")' "$RAW" > /dev/null; then
  jq -r '.structured_output | tojson' "$RAW" > "$EP_DIR/scene.json.tmp"
else
  cp "$RAW" "$EP_DIR/scene.json.tmp"
fi

if [ ! -s "$EP_DIR/scene.json.tmp" ]; then
  echo "generate-script: ERROR claude -p produced no usable scene; raw output at $RAW" >&2
  exit 1
fi

# Validate the extracted text is itself JSON. If not, look for a salvageable
# scene.json that Claude might have written to disk via a tool call before we
# locked tools down — handle this defensively even now that --tools is set,
# since the tool-disable safety net could be bypassed if upstream changes.
if ! jq -e . "$EP_DIR/scene.json.tmp" > /dev/null 2>&1; then
  for candidate in "$REPO/scene.json" "$EP_DIR/scene.json"; do
    if [ -f "$candidate" ] && jq -e '.title and .cast and .lines' "$candidate" > /dev/null 2>&1; then
      echo "generate-script: claude returned prose, salvaging scene from $candidate" >&2
      mv "$candidate" "$EP_DIR/scene.json.tmp"
      break
    fi
  done
fi
if ! jq -e . "$EP_DIR/scene.json.tmp" > /dev/null 2>&1; then
  echo "generate-script: ERROR extracted result is not valid JSON; raw at $RAW" >&2
  exit 1
fi

# Normalize known schema drift before gating. claude -p's --json-schema is
# advisory in practice; the model occasionally emits speaker_id instead of
# speaker, accessed_date instead of accessed, and tacks on extra fields the
# schema marks additionalProperties: false. Idempotent — fields already in
# canonical shape pass through untouched.
jq '
  .cast |= map(del(.role))
  | .sources |= map(
      (if .accessed_date then .accessed = .accessed_date else . end)
      | del(.accessed_date, .authors, .published_date)
    )
  | .lines |= map(
      (if .speaker_id then .speaker = .speaker_id else . end)
      | del(.speaker_id, .id)
    )
' "$EP_DIR/scene.json.tmp" > "$EP_DIR/scene.json"
rm -f "$EP_DIR/scene.json.tmp"

# 8. Gates — fail loudly per brainstorm decision
python3 "$REPO/lib/validate-scene.py" "$EP_DIR/scene.json"
python3 "$REPO/lib/lint-dramabox.py"  "$EP_DIR/scene.json"

# 9. Stats
echo "generate-script: scene written: $EP_DIR/scene.json" >&2
echo "  cast:    $(jq -r '[.cast[].id] | join(", ")' "$EP_DIR/scene.json")" >&2
echo "  sources: $(jq '.sources | length' "$EP_DIR/scene.json")" >&2
echo "  lines:   $(jq '.lines | length' "$EP_DIR/scene.json")" >&2
