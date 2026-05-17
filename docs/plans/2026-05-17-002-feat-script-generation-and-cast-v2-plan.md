---
title: "feat: Claude-generated scripts + real cast + lint gating (v2)"
type: feat
status: active
date: 2026-05-17
origin: docs/brainstorms/2026-05-17-script-generation-and-cast-v2-brainstorm.md
builds_on:
  - docs/plans/2026-05-17-001-feat-remote-render-pipeline-plan.md
  - docs/notes/v1-learnings.md
  - docs/spikes/dramabox-evox2.md
---

# feat: Claude-generated scripts + real cast + lint gating (v2)

## Overview

Build everything between "user types a topic" and "the v1 render pipeline
takes a `scene.json`":

- A real two-host cast with WPM-screened LibriVox voice references.
  The WAV files live **in the repo** at `characters/voices/*.wav`; the
  renderer syncs them up to khazad before each run. `voice_ref` paths in
  manifests and scenes are **repo-relative** (e.g. `"characters/voices/host_alice.wav"`).
- A locked-down scene schema and runtime validator
  (`schemas/scene.schema.json` + `lib/validate-scene.py`)
- A rule-based DramaBox prompt linter
  (`lib/lint-dramabox.py`) encoding the failure modes from
  [`docs/notes/v1-learnings.md`](../notes/v1-learnings.md)
- Two system-prompt files (`prompts/{dramabox-format,research-prefix}.md`)
- A new `./prosody-script "<topic>"` bash entrypoint that wraps `claude -p`
  and produces `episodes/<slug>/scene.json`
- A mechanical jq-driven show-notes generator (`lib/show-notes.sh`)

The existing v1 `./prosody-render <scene.json>` stays as the second
script. **Two scripts, not one** — the user explicitly prefers
`./prosody-script "<topic>"` followed by `./prosody-render
episodes/<slug>/scene.json` over a unified entrypoint with mode detection.

End state: two bash commands turn a topic string into a sourced, voice-
clean, two-host podcast episode.mp3, with the voice references checked
into the repo and automatically synced to the render box.

## Problem Statement

The v1 pipeline (commit `0cbc0eb`) reliably turns a hand-written
`scene.json` into a playable `episode.mp3`, but every step before that is
still manual. Three v1 listening findings have to be solved together for
the project to be recognizable as the brainstorm's "personal podcast
generator":

1. **Cadence sounds off** — voice references dominate pacing (v1-learnings §2).
2. **Prompt format is fragile** — `A {gender} {non-speaks-verb}` openers leak
   into audio (v1-learnings §1).
3. **Hand-writing scenes is friction** — the whole point of `prosody` is
   `give it a topic, get an episode`.

The brainstorm scoped these as a single v2 chunk because each fix needs the
others to be useful (see brainstorm: `docs/brainstorms/2026-05-17-script-generation-and-cast-v2-brainstorm.md`).

## Proposed Solution

Two commands, used in sequence:

```bash
./prosody-script "what is a pencil"
# → episodes/2026-05-17-what-is-a-pencil/scene.json + show-notes.md

./prosody-render episodes/2026-05-17-what-is-a-pencil/scene.json
# → episodes/2026-05-17-what-is-a-pencil/episode.mp3
```

```mermaid
flowchart TD
    A[./prosody-script "topic"] --> C[lib/cast-from-topic.py<br/>all active hosts]
    C --> D[lib/generate-script.sh<br/>claude -p with --json-schema]
    D --> E[scene.json on disk]
    E --> F[lib/validate-scene.py<br/>refs + repo-relative voice paths]
    F --> G[lib/lint-dramabox.py<br/>prompt format rules]
    G --> H[lib/show-notes.sh<br/>jq → markdown → show-notes.md]
    F -- fail --> X1[exit 1, edit prompts, re-run]
    G -- fail --> X2[exit 1, edit prompts, re-run]

    A2[./prosody-render scene.json] --> S[sync characters/voices/<br/>tar → ssh → tar]
    S --> R[v1 render-scene.py orchestration<br/>per-line warm-server renders]
    R --> ST[lib/stitch.sh<br/>ffmpeg concat + loudnorm]
    ST --> Z[episodes/slug/episode.mp3]
```

Decoupled: each script does one thing. Re-running the renderer doesn't
re-cost `claude -p`; re-running the script-gen doesn't re-render
correctly-rendered wavs.

Why two scripts: the user explicitly preferred this over a unified
entrypoint with mode detection. Decoupling makes the workflow easier to
reason about and reduces argv heuristics.

Why voices in the repo: they're small (~600 KB each at 24 kHz mono 13 s),
they're project state we want versioned, and a single tar-over-ssh sync
before each render keeps remote storage in lockstep with the local
characters/ directory without any per-file rsync ceremony.

## Technical Approach

### Architecture

**Repo layout after this plan:**

```
podcast-generator/
├── prosody-script                   # NEW: topic → scene.json (claude -p wrapper)
├── prosody-render                   # KEEP: scene.json → episode.mp3 (v1)
├── characters/
│   ├── manifest.json                # NEW: 2-host cast with repo-relative voice paths
│   └── voices/
│       ├── host_alice.wav           # NEW: committed; ~600 KB, 24 kHz mono ~13 s
│       └── host_ben.wav             # NEW: committed
├── prompts/
│   ├── dramabox-format.md           # NEW: prompt-grammar rules
│   └── research-prefix.md           # NEW: research + writing scaffold
├── schemas/
│   └── scene.schema.json            # NEW: draft-07 JSON Schema
├── lib/
│   ├── cast-from-topic.py           # NEW: returns all active hosts
│   ├── generate-script.sh           # NEW: claude -p orchestrator
│   ├── validate-scene.py            # NEW: semantic checks against repo paths
│   ├── lint-dramabox.py             # NEW: prompt-format linter
│   ├── show-notes.sh                # NEW: jq → markdown
│   ├── render-scene.py              # MODIFY (sync voices + relative-path translation)
│   ├── stitch.sh                    # KEEP
│   └── dramabox-server.py           # KEEP
├── scenes/
│   └── hello-prosody.json           # MIGRATE: replace bundled refs with new repo cast
└── docs/
    ├── brainstorms/
    ├── plans/
    ├── notes/
    └── spikes/
```

**`.gitignore` change:** drop `characters/voices/` from any ignore patterns
(was never there, but worth confirming) — these WAVs are versioned.

### Verified `claude -p` flag set

Pre-plan verification against `claude` v2.1.126 (`/opt/homebrew/bin/claude`):

| Flag | Status | Use in this plan |
|---|---|---|
| `--print` / `-p` | ✓ | non-interactive |
| `--output-format json` | ✓ | structured single-result output |
| `--json-schema "$SCHEMA"` | ✓ | structural validation; takes content literal |
| `--append-system-prompt "$PROMPT"` | ✓ | inject our two prompt files |
| `--allowedTools "WebSearch,WebFetch,Read"` | ✓ | tool whitelist; tool names confirmed |
| `--permission-mode bypassPermissions` | ✓ | substitute for the original spec's "acceptAll" — safe given tool whitelist (no Bash/Edit/Write) |
| `--max-budget-usd "${PROSODY_BUDGET:-3}"` | ✓ | configurable cap, default $3 |
| `--max-turns N` | ✗ **does not exist** | rely on budget cap + Claude's self-discipline; document this in the plan |

A `claude /login` may be required once on a fresh shell before this works.
Plan acceptance includes "user is logged in" as a precondition.

### Implementation Phases

#### Phase 1 — Scene schema + semantic validator

**Goal:** Lock down the contract Claude writes against. Two artifacts:

1. **`schemas/scene.schema.json`** — draft-07 JSON Schema, adapted from the
   original brainstorm spec
   (`docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md`
   §"The scene schema"). Key constraints:
   - `title`, `description`, `sources`, `cast`, `lines` required
   - `sources.minItems = 3` (forces real research)
   - `sources[].key_facts.minItems = 1` (forces *specific* facts, not URL dumps)
   - `cast.minItems = 1`; each cast entry has `id`, `name`, `description`,
     `personality`, `voice_ref` (all required)
   - `cast[].description` — short physical/voice characterization ("Mid-30s woman, warm conversational register"). Used for the speaker-description prefix grammar.
   - `cast[].personality` — substantive personality/perspective field
     ("Curious, asks beginner questions on behalf of the audience...").
     Used by `claude -p` to shape *what* the character says, not how
     they sound. Separating from `description` makes each field's role
     clearer to both writers and Claude.
   - `lines.minItems = 4`; each line has `speaker`, `prompt`, `transcript`
   - `lines[].source_ids[]` matches `^s[0-9]+$`
   - `cast[].id` matches `^[a-z][a-z0-9_]*$`
   - `cast[].voice_ref` — repo-relative path, must start with
     `characters/voices/` (validator enforces; schema can hint via pattern)

2. **`lib/validate-scene.py`** — runtime checks the schema can't enforce:
   - Every `lines[].speaker` exists in `cast[].id`
   - Every `lines[].source_ids[]` exists in `sources[].id`
   - Every `cast[].voice_ref` is repo-relative (starts with
     `characters/voices/`) AND exists as a file under the repo root.
     The validator does NOT check remote — the sync step in
     `render-scene.py` is responsible for putting the files in the right
     remote location.
   - Every `sources[].url` parses with `urlparse`
   - Exit 0 on success; exit 1 with a clear error per failure

   Invoked from `render-scene.py` before launching the warm server (and
   thus before the voice sync), and from `generate-script.sh` immediately
   after `claude -p` returns.

**Acceptance:**
- [x] `schemas/scene.schema.json` is valid draft-07 (verify with `jq` + a JSON Schema tool)
- [x] `validate-scene.py scenes/hello-prosody.json` passes
- [x] Synthetic broken scene (missing speaker, dangling source_id) fails with a clear message
- [ ] Schema is round-trippable: `claude -p ... --json-schema "$(cat schemas/scene.schema.json)"` accepts it without error

#### Phase 2 — DramaBox prompt linter

**Goal:** Encode the rules from `docs/notes/v1-learnings.md` §1 + the
original brainstorm spec into `lib/lint-dramabox.py`. Runs immediately
after `validate-scene.py`; if either fails, the run aborts before any
GPU work.

**Rules to enforce (errors — abort run):**

1. **Prompt prefix grammar** — every line's `prompt` must open with one of:
   - `^A (man|woman) speaks\b` (with optional adverb, then comma)
   - `^(He|She|They) \w+` (pronoun + verb)
   - any other opener that starts with text outside the `(He|She|They|A man|A woman) ...` shape **fails the lint**.
2. **Must end at closing quote.** `stripped[-1] == '"'`; trailing description is forbidden.
3. **Must contain at least one quoted dialogue section.**
4. **Forbidden words inside quotes** — `ahem, pfft, sigh(s), gasp(s), cough(s)` would be vocalized literally.
5. **Markdown punctuation** — no `*`, `_`, `` ` ``, `#` anywhere in the prompt.
6. **Split laughs** — `"Ha ha ha"` etc. should be `"Hahaha"`.
7. **Gender consistency** — if the cast member's `voice_attributes.gender ==
   "female"`, the *outside-quotes* portion of the prompt must not contain
   `he, him, his, man, boy, guy`. Mirror for male.

**Rules to enforce (warnings — non-fatal):**

8. **Bare acronyms** — lowercase `ffmpeg`, `jq`, `json`, `api`, `mp3`,
   `llm`, `tts` etc. inside quotes. Print warning to stderr; don't abort.
   (v1-learnings §3.)

Invoked: `python lib/lint-dramabox.py <scene.json> <cast.json|inline cast>`.
For v2 the cast is read from the scene itself (cast is embedded in scene
per the schema).

**Acceptance:**
- [x] `lint-dramabox.py scenes/hello-prosody.json` passes cleanly (after
      the post-v1 prompt fixes that already landed in commit `6b0e359`)
- [x] Synthetic bad scene with one violation per rule produces exactly
      that many error lines, mapped to the right line indices
- [x] Acronym warnings print but exit code is still 0 if no errors

#### Phase 3 — Voice sourcing: 2 hosts from LibriVox

**Goal:** Two real voice references in `characters/voices/`, screened for
podcast WPM per `docs/notes/v1-learnings.md` §2.

Procedure (manual, ~30–60 min):

```bash
# 1. Browse LibriVox solo readings — pick non-fiction or modern reads
#    for natural cadence; avoid Shakespeare/poetry.
#    https://librivox.org/search?primary_key=0&search_category=author&search_page=1&search_form=get_results
#
# 2. Find one clear male reader, one clear female reader.
#    WPM check: pick a passage, count words spoken in 30 s, multiply by 2.
#    Target: 150–180 WPM. Drop anything <140 or >200.
#
# 3. Download the candidate chapter as MP3.
#
# 4. Pick a 12–15 s segment from the middle (skip the boilerplate
#    LibriVox intro/outro, which is read in a different style).
#
# 5. Convert to 24 kHz mono WAV:
ffmpeg -i candidate.mp3 -ss <start> -t 13 -ar 24000 -ac 1 host_alice.wav

# 6. Smoke-test by rendering one line through DramaBox using the new ref
#    (use prosody-render with a 1-line scene as the test harness).
#    Listen: does the output sound like the reference?
#    If cloning is weak, try a different 12 s segment from the same
#    reader, or pick a different reader.
#
# 7. Commit the WAVs and the manifest entry only when smoke test passes.
```

**Smoke-test scene** (`scenes/voice-smoke-test.json`): one line per
candidate voice with a trivial prompt. Use this as the per-voice gating
test. Keep it in the repo; it doubles as a regression-test against
DramaBox model updates.

**Naming convention:**
- `host_alice` and `host_ben` are placeholder IDs from the original spec.
  You can rename them at any time — the IDs are internal. Names in
  `manifest.json.cast[].name` are what show up in show notes.

**Acceptance:**
- [ ] Two `characters/voices/*.wav` files exist, 12–15 s each, 24 kHz mono.
- [ ] Both pass the per-voice smoke test: rendered audio clearly clones
      the reference voice when asked to.
- [ ] WPM measurements documented in `characters/manifest.json` voice_attributes.

#### Phase 4 — Character manifest

**Goal:** Write `characters/manifest.json` with the 2 sourced hosts.

Shape (adapted from the original brainstorm spec; splits the single
`description` into a physical/voice `description` plus a substantive
`personality` field per the user's late-arriving feedback):

```jsonc
{
  "characters": [
    {
      "id": "host_alice",
      "role": "host",
      "name": "Alice",
      "description": "Mid-30s woman with a warm, conversational register. Laughs easily; not overly polished.",
      "personality": "The audience surrogate. Curious, asks beginner questions without embarrassment, then follows up on the answers she half-understood. Allergic to false confidence — would rather say 'I don't know, that's why I'm asking' than fake expertise. Notices when something surprises her and says so. Slightly skeptical of grand claims; will push back gently on her co-host if a fact sounds too clean.",
      "voice_ref": "characters/voices/host_alice.wav",
      "voice_attributes": {
        "gender": "female",
        "age_range": "30-40",
        "register": "warm, conversational",
        "wpm_measured": 165
      },
      "prefix_examples": [
        "Alice speaks with curiosity,",
        "A woman speaks warmly,",
        "She pauses, then says,",
        "She laughs,"
      ],
      "expertise_tags": ["generalist"],
      "active": true
    },
    {
      "id": "host_ben",
      "role": "host",
      "name": "Ben",
      "description": "Late-30s man with a measured, slightly dry register. Doesn't raise his voice; precise diction.",
      "personality": "The fact-checker. Comfortable saying 'actually, that's a common misconception' without being smug. Reaches for analogies when explaining something technical, then admits when the analogy breaks down. Quietly competitive — likes being the one who already read the paper. Will concede a point when Alice is right and means it.",
      "voice_ref": "characters/voices/host_ben.wav",
      "voice_attributes": {
        "gender": "male",
        "age_range": "35-45",
        "register": "measured, dry",
        "wpm_measured": 170
      },
      "prefix_examples": [
        "Ben speaks thoughtfully,",
        "A man speaks calmly,",
        "He pauses, then says,",
        "He pushes back,"
      ],
      "expertise_tags": ["generalist"],
      "active": true
    }
  ]
}
```

**Why `description` and `personality` are separate fields:**

- `description` informs *how the voice should sound* — used by Claude to
  pick gender-consistent pronouns and adverbs, and used by the linter's
  gender consistency rule. It's reference material for the speaker
  description prefix.
- `personality` informs *what the character should say* — used by Claude
  when writing dialogue. It tells Claude how this character thinks, what
  they value, how they react. The model can lift specific behaviors
  ("admits when an analogy breaks down") into actual line writing.

Examples above are **first-draft sketches**. During Phase 3-4 execution
the user will likely tune the personality fields to taste — they're
text data, no schema migration cost.

Critical: every entry in `prefix_examples` must pass the linter's prompt
prefix grammar rule. The examples are what Claude will mimic when writing
scene line prompts; if any example is unsafe, Claude will produce unsafe
prompts.

**Acceptance:**
- [x] `manifest.json` parses
- [x] `voice_ref` paths exist
- [x] All `prefix_examples` for both characters pass `lint-dramabox.py`
      when injected into a probe scene
- [ ] `voice_attributes.gender` matches what the voice actually sounds
      like (sanity check by ear)

#### Phase 5 — Cast selection (trivial v2)

**Goal:** Write `lib/cast-from-topic.py`. With no guests, the function is
trivial: return all `role: host` entries with `active: true`.

```python
# lib/cast-from-topic.py
import argparse, json, sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("topic", help="topic string (unused in v2; reserved for guest scoring)")
    ap.add_argument("--manifest", default=REPO / "characters/manifest.json")
    ap.add_argument("--explicit", help="comma-separated cast IDs to force-include")
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text())
    chars = {c["id"]: c for c in manifest["characters"]}

    if args.explicit:
        wanted = [s.strip() for s in args.explicit.split(",") if s.strip()]
        missing = [w for w in wanted if w not in chars]
        if missing:
            print(f"unknown cast IDs: {missing}", file=sys.stderr); sys.exit(1)
        cast = [chars[w] for w in wanted]
    else:
        cast = [c for c in manifest["characters"] if c.get("active") and c["role"] == "host"]

    json.dump({"cast": cast}, sys.stdout, indent=2)

if __name__ == "__main__":
    main()
```

The `--explicit` flag from the original brainstorm spec works here; it
short-circuits the scoring and lets the user force a specific cast.

**Acceptance:**
- [x] `python lib/cast-from-topic.py "any topic"` emits both hosts as JSON
- [x] `--explicit host_alice` emits just Alice
- [x] `--explicit nonexistent_id` exits 1

#### Phase 6 — Prompt files

**Goal:** Two prompt files, both committed as data. Used together by
`generate-script.sh` to build the `--append-system-prompt` payload.

**`prompts/dramabox-format.md`** — the verbatim DramaBox prompt-format
guide from the upstream README, with our v1-learnings annotations.
Structure mirrors the original brainstorm spec's draft of this file, plus
the refinements from v1-learnings:

```markdown
# DramaBox prompt format — MANDATORY

Lines flagged with ⚠️ are annotations from prosody, not from the upstream README.

## Structure

  <speaker description>, "<dialogue>" <action direction> "<more dialogue>"

⚠️ The opening <speaker description> is REQUIRED. Every line starts with one.
⚠️ The line MUST end at the last closing quote mark. No trailing description.

## ⚠️ Allowed speaker-description forms (post-v1 empirical finding)

Only TWO grammars reliably stay out of the audio:

  GOOD:   A (man|woman) speaks [adverb],   ← canonical DramaBox form
  GOOD:   (He|She|They) {verb},            ← pronoun + any verb

  BAD:    A (man|woman) {non-speaks verb}, ← gets vocalized
          e.g. "A woman responds with curiosity,"

If you want to express "responds with curiosity" or "explains" or
"asks," use the pronoun form instead: "She responds with curiosity,"
or "He explains," — not "A woman responds with curiosity,".

## [... rest of the format guide, sounds-inside-quotes, etc. ...]

## ⚠️ Acronym pronunciation

DramaBox pronounces acronyms as a single word, not letter-by-letter.
Inside quotes:
  GOOD:  "F F M peg" "J S O N" "M P three"
  BAD:   "ffmpeg" "json" "mp3"          ← will be read as words

Prefer natural-language substitutions when possible ("a stitching tool"
instead of "ffmpeg").
```

**`prompts/research-prefix.md`** — research process + output rules + script
guidance. Encodes brand-style + the v1-learnings rules. Closely tracks
the brainstorm spec's draft; key sections:

- Process (web_search 3-5 queries; web_fetch sources; build sources array; write script)
- Cast injection block (`CAST WILL BE INJECTED HERE — see the cast block at the end of this message.`)
- Prompt format (references `dramabox-format.md` above)
- Transcript field rules (with the same prompt vs transcript example from the spec)
- Script guidance (12–20 lines, open with hook, close with takeaway, vary line length, friction over agreement)
- Output instruction (return JSON matching the schema; nothing else)

**Acceptance:**
- [x] Both files exist, render as valid markdown.
- [x] Their combined length fits comfortably in Claude's system-prompt
      budget (< 8 KB total).
- [x] Every example prompt inside the files passes `lint-dramabox.py` when
      extracted and run through the linter (no self-contradiction).

#### Phase 7 — Script generation orchestrator (`lib/generate-script.sh`)

**Goal:** The bash wrapper around `claude -p` that ties everything
together. Closely matches the original brainstorm spec's sketch.

```bash
#!/usr/bin/env bash
# lib/generate-script.sh — orchestrates one claude -p script-gen call
set -euo pipefail

DESC="${1:?usage: generate-script.sh <topic-description> <episode-dir>}"
EP_DIR="${2:?}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$EP_DIR"

# 1. Pick the cast (env var overrides scoring)
if [[ -n "${CAST:-}" ]]; then
  python3 "$REPO/lib/cast-from-topic.py" "$DESC" --explicit "$CAST" \
    > "$EP_DIR/cast.json"
else
  python3 "$REPO/lib/cast-from-topic.py" "$DESC" \
    > "$EP_DIR/cast.json"
fi

# 2. Build the system prompt
SYSTEM_PROMPT="$(cat "$REPO/prompts/dramabox-format.md")
---
$(cat "$REPO/prompts/research-prefix.md")"

# 3. The user-message payload — topic + concrete cast
USER_MSG="TOPIC: $DESC

CAST FOR THIS EPISODE:
$(cat "$EP_DIR/cast.json")"

# 4. The schema is passed literally; jq compacts it onto one line so the
#    shell doesn't choke on multi-line quoting
SCHEMA="$(jq -c '.' "$REPO/schemas/scene.schema.json")"

# 5. Cost cap is configurable; default $3
BUDGET="${PROSODY_BUDGET:-3}"

# 6. Invoke claude -p
claude -p \
  --append-system-prompt "$SYSTEM_PROMPT" \
  --output-format json \
  --json-schema "$SCHEMA" \
  --allowedTools "WebSearch,WebFetch,Read" \
  --permission-mode bypassPermissions \
  --max-budget-usd "$BUDGET" \
  "$USER_MSG" \
  | jq -r '.result // .structured_output // empty' \
  > "$EP_DIR/scene.json.tmp"

if [ ! -s "$EP_DIR/scene.json.tmp" ]; then
  echo "ERROR: claude -p emitted no usable scene; raw output above" >&2
  exit 1
fi
mv "$EP_DIR/scene.json.tmp" "$EP_DIR/scene.json"

# 7. Gates
python3 "$REPO/lib/validate-scene.py" "$EP_DIR/scene.json"
python3 "$REPO/lib/lint-dramabox.py"  "$EP_DIR/scene.json"

# 8. Stats
echo "scene written: $EP_DIR/scene.json"
echo "  cast:    $(jq -r '[.cast[].id] | join(", ")' "$EP_DIR/scene.json")"
echo "  sources: $(jq '.sources | length' "$EP_DIR/scene.json")"
echo "  lines:   $(jq '.lines | length' "$EP_DIR/scene.json")"
```

**Subtle choices:**
- We extract the scene with `jq -r '.result // .structured_output // empty'`
  because the exact key Claude uses for the structured output isn't yet
  pinned — verify during Phase 1 of execution and update the jq path.
- `--max-turns` is **not** passed (doesn't exist in this CLI version);
  budget cap + Claude's discipline is the only ceiling.
- On lint or validator failure, no retry — the user re-runs after
  inspecting the failure (matches the brainstorm decision).

**Acceptance:**
- [ ] Running against a trivial topic like `"what is a pencil"` produces
      a valid scene.json that passes both validators.
- [ ] `PROSODY_BUDGET=1 ./lib/generate-script.sh ...` caps spend at $1.
- [ ] `CAST=host_alice ./lib/generate-script.sh ...` produces a single-host
      cast in the output scene.
- [ ] Run is reproducible: same topic + same prompts produces a similar
      scene (we don't expect byte-equality from Claude, but shape and
      cast should be stable).

#### Phase 8 — Show notes (`lib/show-notes.sh`)

**Goal:** Mechanical jq → markdown transform. Verbatim from the original
brainstorm spec; useful even on hand-written scenes.

```bash
#!/usr/bin/env bash
# lib/show-notes.sh — build show notes from scene.json
set -euo pipefail
EP_DIR="${1:?usage: show-notes.sh <episode-dir>}"
SCENE="$EP_DIR/scene.json"
OUT="$EP_DIR/show-notes.md"

jq -r '
  . as $root |
  (reduce .cast[] as $c ({}; . + {($c.id): $c.name})) as $names |

  "# " + .title + "\n\n" +
  .description + "\n\n" +
  "## Cast\n\n" +
  ([.cast[] | "- **" + .name + "** — " + .description] | join("\n")) +
  "\n\n## Transcript\n\n" +
  ([.lines[] | "**" + ($names[.speaker] // .speaker) + ":** " + .transcript +
    (if (.source_ids // []) | length > 0
     then " [" + ((.source_ids | join(","))) + "]"
     else "" end)
  ] | join("\n\n")) +
  "\n\n## Sources\n\n" +
  ([.sources[] | "- **[" + .id + "]** [" + .title + "](" + .url + ")" +
    (if .publisher then " — " + .publisher else "" end) +
    (if .accessed then " (accessed " + .accessed + ")" else "" end) +
    "\n  Key facts:\n" +
    ([.key_facts[] | "  - " + .] | join("\n"))
  ] | join("\n\n"))
' "$SCENE" > "$OUT"

echo "show notes written: $OUT"
```

**Acceptance:**
- [x] Produces `show-notes.md` from a valid scene.json
- [x] Speaker names (`Alice`, not `host_alice`) are used in the transcript
- [x] Source citations `[s1,s2]` appear inline on lines that have them
- [x] Bibliography at the bottom includes all sources with their key_facts

#### Phase 9 — Script-gen entrypoint (`./prosody-script`)

**Goal:** New top-level command that takes a topic string and produces a
validated, linted `scene.json` (plus `show-notes.md`). Does NOT call
`prosody-render` — by user preference, rendering is the second command,
explicitly invoked.

```bash
#!/usr/bin/env bash
# prosody-script — turn a topic string into a scene.json + show-notes.md
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TOPIC="${1:?usage: prosody-script \"<topic>\"}"

# Derive slug deterministically from the topic
SLUG="$(date +%Y-%m-%d)-$(printf '%s' "$TOPIC" \
       | tr '[:upper:]' '[:lower:]' \
       | tr -c 'a-z0-9' '-' \
       | sed -E 's/-+/-/g; s/^-//; s/-$//' \
       | cut -c1-50)"
EP_DIR="$REPO/episodes/$SLUG"
mkdir -p "$EP_DIR"

echo "==> generating script: $TOPIC"
"$REPO/lib/generate-script.sh" "$TOPIC" "$EP_DIR"

echo "==> show notes"
"$REPO/lib/show-notes.sh" "$EP_DIR"

echo "done:"
echo "  $EP_DIR/scene.json"
echo "  $EP_DIR/show-notes.md"
echo ""
echo "next: ./prosody-render $EP_DIR/scene.json"
```

The closing `next:` hint reminds the user (and any future automation)
what command to run after script-gen succeeds.

**Acceptance:**
- [ ] `./prosody-script "what is a pencil"` produces a valid scene.json
      and a show-notes.md in ~5-20 min (depends on Claude's research depth).
- [x] Same topic string twice produces the same slug (deterministic).
- [ ] Re-running with an existing scene.json overwrites it (no warning;
      the user opted in by running the command).
- [ ] Exit code is non-zero if either the validator or the linter rejects
      Claude's output; partial files are left in place for inspection.

#### Phase 10 — `prosody-render`: add voice sync + path translation

**Goal:** Modify the existing `prosody-render` and `lib/render-scene.py`
to (a) sync `characters/voices/` to khazad before launching the warm
server, and (b) translate repo-relative `voice_ref` paths to remote paths
when sending render requests.

**Sync step (in `render-scene.py`, before `_push_server()`):**

```python
def _sync_voices() -> None:
    """tar | ssh tar -x — push characters/voices/ to ~/prosody/characters/voices/."""
    voices = REPO_ROOT / "characters" / "voices"
    if not voices.is_dir():
        return  # bootstrap state: no voices yet
    cmd = (
        f"tar -cf - -C {shlex.quote(str(REPO_ROOT))} characters/voices/ "
        f"| ssh {REMOTE} 'mkdir -p ~/prosody/characters && "
        f"tar -xf - -C ~/prosody/'"
    )
    subprocess.run(["bash", "-c", cmd], check=True)
    ok("synced characters/voices/ to remote")
```

**Path translation (in the per-line render loop):**

```python
def _to_remote_voice_path(voice_ref: str) -> str:
    """Translate a repo-relative voice path to its location on khazad."""
    if voice_ref.startswith("characters/voices/"):
        return f"/home/sdangel/prosody/{voice_ref}"
    # Defensive: bare basenames or other relative shapes still work
    raise SystemExit(
        f"voice_ref must be repo-relative starting with 'characters/voices/': "
        f"got {voice_ref!r}"
    )
```

Then in the request loop:
```python
req = {
    "command": "render",
    "prompt": line["prompt"],
    "voice_ref": _to_remote_voice_path(speaker["voice_ref"]),  # translated
    "output": remote_path,
    ...
}
```

**Validator update:** `validate-scene.py` now checks `voice_ref` is
repo-relative AND the file exists in the local repo (not on remote).

**Hello-prosody migration:** also part of this phase. Copy
`/home/sdangel/spike/DramaBox/assets/voices/male_old_movie.wav` and
`/home/sdangel/spike/DramaBox/assets/voices/female_american.wav` into
`characters/voices/` and update `scenes/hello-prosody.json`'s cast to
reference the new repo-relative paths. (Or, if the Phase 3 LibriVox
sourcing happened first, replace the bundled cast entirely with the new
hosts — cleaner.)

**Acceptance:**
- [ ] `./prosody-render scenes/hello-prosody.json` produces the same
      audible episode after the migration, with `voice_ref` paths
      pointing under `characters/voices/`.
- [ ] First render after a fresh checkout (no `~/prosody/characters/`
      on remote) syncs cleanly and renders without error.
- [ ] Second render is fast — sync overwrites the same files, no other
      changes needed.
- [x] `validate-scene.py` rejects an absolute path or a path outside
      `characters/voices/`.

#### Phase 11 — End-to-end acceptance run

**Goal:** Pick a real topic, run both commands in sequence, evaluate the
result.

Suggested first topic: something with rich web sources and not too
controversial. Examples: `"why is the sky blue"`, `"the history of the
podcast"`, `"what makes a sourdough starter active"`.

Procedure:
1. `claude /login` if needed (one-time per shell).
2. `./prosody-script "<topic>"` — wait for script + show-notes (~5-20 min).
3. Read `show-notes.md`. Sanity-check at least one source URL — does
   the cited fact actually appear in the linked page?
4. `./prosody-render episodes/<slug>/scene.json` — wait for episode.mp3
   (~25-40 min, dominated by the per-line render time).
5. Listen on headphones.
6. Capture any new findings into `docs/notes/v2-learnings.md` (companion
   to v1-learnings.md).

**Acceptance:**
- [ ] One real-topic episode produced end-to-end with no manual editing
      of scene.json between `./prosody-script "..."` and
      `./prosody-render`.
- [ ] User confirms audible quality is meaningfully better than v1
      (cadence, no prefix leak, no acronym mispronunciation).
- [ ] User confirms `show-notes.md` is accurate — at least one source per
      claim, URLs work, key_facts actually appear in the sources.

## Alternative Approaches Considered

| Alternative | Why rejected |
|---|---|
| Split: linter + schema first, script-gen later | Leaves audible quality identical to v1; no listener-visible progress (see brainstorm: §"Why This Approach"). |
| Two-pass `claude -p` (research, then write) | Premature optimization; we don't yet know how often we re-iterate. Adds intermediate `sources.json` format. Revisit if re-iteration cost hurts. |
| Auto-retry on lint failure | Each `claude -p` call costs up to $3; baked-in retries compound cost invisibly. Brainstorm explicitly decided against this. |
| Claude picks its own cast | Original brainstorm rejected this. Deterministic cast keeps episodes reproducible and prevents Claude from inventing `voice_ref` paths that don't exist. |
| Include guests in v2 | Doubles voice-sourcing time without much episode-quality payoff for the first generated show. Two hosts is enough. |
| Use TTS-synthetic voice references (Kokoro / ElevenLabs) | Requires an external API; adds a tool dependency. LibriVox is PD, free, and the WPM screening fixes the v1 cadence concern just as well. |
| Whisper-based quality gate (auto-transcribe + diff) | Future v3 idea; not required for first generated episode (manual audible check stays the gate). |

## System-Wide Impact

### Interaction Graph

```
./prosody-script "topic"
  └─→ lib/generate-script.sh
        ├─→ lib/cast-from-topic.py            (reads characters/manifest.json)
        ├─→ subprocess: claude -p
        │     ├─→ Anthropic API (web_search, web_fetch on URLs)
        │     └─→ structured JSON output (validated against schema in-flight)
        ├─→ lib/validate-scene.py             (refs + repo-relative voice file existence)
        └─→ lib/lint-dramabox.py              (7 hard rules + 1 warning rule)
        └─→ lib/lint-dramabox.py              (7 hard rules + acronym warnings)
  └─→ lib/show-notes.sh                       (jq → markdown)

./prosody-render episodes/<slug>/scene.json   (separate invocation by user)
  └─→ lib/render-scene.py                     (v1 pipeline + voice sync)
        ├─→ tar -cf - characters/voices/ | ssh khazad tar -xf - -C ~/prosody/
        ├─→ ssh khazad → lib/dramabox-server.py
        │     └─→ per line: TTSServer.generate_to_file → wav on remote disk
        └─→ ssh cat → local segments/NNN_speaker.wav
  └─→ lib/stitch.sh                           (ffmpeg concat + loudnorm)
```

Trace two levels out from anything new:
- `generate-script.sh` failure → fatal exit, no remote impact (we haven't
  touched the render box yet).
- `validate-scene.py` failure → fatal exit before render-scene.py spawns
  the warm server. No GPU cost incurred.
- `lint-dramabox.py` failure → same; budget already spent on `claude -p`
  but no compute on khazad.
- A successfully-generated-but-bad scene → render runs, produces audio,
  user catches at listen step. No automatic recovery.

### Error & Failure Propagation

| Failure | Detected at | Recovery |
|---|---|---|
| `claude` not logged in | `generate-script.sh` exit non-zero | User runs `claude /login` once; re-runs |
| `claude -p` exceeds budget cap | `generate-script.sh` (Claude exits with budget error) | User raises `PROSODY_BUDGET` or shortens system prompt |
| `claude -p` returns non-JSON output | `jq` extraction fails → empty `scene.json.tmp` → explicit exit | User inspects raw output, tunes prompt |
| Schema validation fails (rare with `--json-schema`) | Claude's structural validator pre-emits | User re-runs |
| `validate-scene.py` finds dangling ref | exit 1 with line number | User re-runs (Claude can fix) or edits scene by hand |
| `lint-dramabox.py` finds rule violation | exit 1 with `line N: <rule>` | User edits prompts/research-prefix.md to teach the rule; re-runs |
| `render-scene.py` per-line render error | continues; final exit 2 | Per-line idempotency carries forward (v1 behavior) |
| llama.cpp coexistence regression | observable in latency log; non-fatal | Documented in v1 spike; carries forward |

### State Lifecycle Risks

- **Episode dir is the unit of state.** `episodes/<slug>/` contains
  `scene.json`, `cast.json`, `segments/*.wav`, `concat.txt`,
  `episode.mp3`, `show-notes.md`. If any phase fails mid-run, the dir is
  left with whatever was produced — the *next* run with the same slug
  picks up where it left off (per-line idempotency). The only file that
  must be deleted manually to force a re-render of script-gen is
  `scene.json`. Worth documenting in README.
- **`claude -p` budget is spent even on failure.** If lint catches a
  violation after Claude has billed the user $3, that's gone. Mitigation:
  the linter rules are duplicated in the system prompt; Claude *should*
  produce lint-clean output most of the time.

### API Surface Parity

`./prosody` is the new public surface. The v1 `./prosody-render` is kept
as an internal fast path. No external API; CLI only.

### Integration Test Scenarios

1. **`./prosody-render scenes/hello-prosody.json`** → identical audible
   behavior to the v1 plan's acceptance test (after the voice-ref
   migration to repo-relative paths). Verifies sync + path translation.
2. **`./prosody-script "what is a pencil"` then `./prosody-render
   episodes/<slug>/scene.json`** → full flow against a low-stakes topic.
   Should produce a 4-8 line episode in ~30-40 min total (5-20 for
   script, 25-30 for render).
3. **Synthetic scene with one prefix-grammar violation** → lint catches
   it; `prosody-script` exits non-zero. User never runs `prosody-render`
   on a bad scene.
4. **Synthetic scene with `voice_ref` pointing to a missing local file**
   → `validate-scene.py` catches it; `prosody-render` aborts before
   syncing or launching the warm server.
5. **`PROSODY_BUDGET=1 ./prosody-script "..."`** → budget cap fires;
   user sees a clear "budget exceeded" message.
6. **Re-run after deleting one wav** → `prosody-render` re-syncs voices,
   re-renders only the missing wav, stitch redoes.
7. **First render on a fresh remote (no `~/prosody/characters/`)** →
   sync step creates the dir and populates it; render proceeds normally.

## Acceptance Criteria

### Functional Requirements

- [ ] `./prosody-script "<topic>"` produces a validated, lint-clean
      `scene.json` + `show-notes.md`.
- [ ] `./prosody-render episodes/<slug>/scene.json` produces an
      `episode.mp3`. Same v1 behavior, now with voice sync up to khazad.
- [x] The cast manifest has 2 hosts with real voice references stored
      under `characters/voices/` in the repo.
- [x] Each cast entry has BOTH `description` (physical/voice) and
      `personality` (behavior/perspective) fields, both substantive.
- [x] The linter catches all 7 hard rules and warns on bare lowercase
      acronyms.
- [x] The scene validator catches dangling speaker/source_id refs and
      missing voice_ref files.
- [ ] An episode-quality A/B against the v1 `hello-prosody.mp3`: cadence
      is more podcast-paced; no prefix leaks; no acronym mispronunciation.

### Non-Functional Requirements

- [ ] One full run (script-gen + render + stitch, 12-line script) under
      $3 and under 45 min on the EVO-X2.
- [x] No new `sudo` invocations anywhere.
- [x] Per-line idempotency from v1 is preserved.
- [x] `claude -p` is invoked with `bypassPermissions` only because the
      tool whitelist is `WebSearch,WebFetch,Read` (no mutation tools).

### Quality Gates

- [ ] `lint-dramabox.py scenes/hello-prosody.json` passes cleanly.
- [x] `validate-scene.py scenes/hello-prosody.json` passes cleanly.
- [x] Every `prefix_examples` entry in `manifest.json` passes the linter
      when probed through a synthetic scene.
- [x] One commit per logical unit (target: 7-10 commits across the plan,
      one per phase, with the scene-schema commit coming first since
      everything else depends on it).

## Success Metrics

- **Time to first Claude-generated episode**: ≤ 8 hours from start of
  `/sht:work` to playing the first generated mp3.
- **Cost per generated episode**: ≤ $3 for `claude -p` + electricity.
- **Audible quality lift over v1**: user confirms ≥ 1 of {cadence, prompt
  format, acronym pronunciation} sounds noticeably better.
- **Re-run friction**: editing a single line in `scene.json` and re-running
  costs $0 (script-gen skipped, only that line re-renders, stitch redoes
  in seconds).

## Dependencies & Prerequisites

### Hard
- v1 pipeline working (commit `0cbc0eb` and beyond)
- `claude` CLI v2.1.x with `--json-schema`, `--max-budget-usd`,
  `--allowedTools`, `--permission-mode`, `--append-system-prompt`
  (verified pre-plan: present in v2.1.126).
- `claude` logged in (`claude /login` once per shell or persistent session).
- `jq` on the Mac (have it).
- `python3` on the Mac (have it; 3.14 from homebrew is fine).
- DramaBox bundled HF cache + venv on khazad (preserved from v1).

### Soft
- A LibriVox account is **not** required — downloads are anonymous.
- A second monitor (or just patience) for the voice-sourcing listen-loop.

## Risk Analysis & Mitigation

Ranked likelihood × impact:

1. **Claude's structured output key isn't `.result`/`.structured_output` as
   guessed.** The brainstorm-spec sketch used `.structured_output`; the
   2026-05 CLI behavior may differ. *Mitigation:* in Phase 7's execution,
   first call with a trivial schema and inspect the raw JSON to confirm
   the key. Patch the `jq` extraction accordingly.
2. **System-prompt grammar rules don't fully constrain Claude.** Even
   with the rules spelled out, Claude may still emit "A woman responds
   with curiosity" forms. *Mitigation:* the linter is the safety net. If
   it fires often, iterate on `prompts/research-prefix.md` to make the
   rule more emphatic. Budget for 2-3 prompt iterations before the first
   clean episode.
3. **LibriVox WPM screening is more work than budgeted.** Many readers
   are clean but read at audiobook pace (~130 WPM). *Mitigation:* allocate
   an hour minimum. If LibriVox isn't yielding fast enough readers, fall
   back to user-recorded voices (the brainstorm left this open).
4. **Budget cap fires before scene completes.** Web research with
   `web_fetch` can be expensive. *Mitigation:* `--max-budget-usd` is
   configurable via `PROSODY_BUDGET`; user can bump it. If $3 is
   consistently insufficient, raise the default in `generate-script.sh`.
5. **`bypassPermissions` is a scary-named flag.** Verified: it bypasses
   permission prompts but does not change tool authorization. With
   `--allowedTools "WebSearch,WebFetch,Read"`, the only thing it
   bypasses is "are you sure you want to web-search?" prompts. Safe in
   context. Document in README.
6. **`cast.json` intermediate file noise.** With 2 hosts it's redundant.
   Decision: keep it. It's tiny (< 1 KB), preserves the audit trail, and
   becomes load-bearing once guests land. Drop later if it bothers us.
7. **The schema's `minItems: 3` on sources may be too strict for trivial
   topics.** A "what is a pencil" episode probably finds ≥ 3 sources but
   "what is the color of the sky" might bottom out at 2. *Mitigation:* if
   this fires, lower to `minItems: 2` post-hoc; the rule is in the
   schema file, not load-bearing across the codebase.

## Resource Requirements

- **Time:** 6-10 hours total. Phase 3 (voice sourcing) is the biggest
  unknown — could be 30 min if a good reader is found quickly, could be
  2+ hours if LibriVox triage is slow.
- **Cost:** $3-10 in Claude API spend (a few iterations to tune prompts,
  then one or two real-topic episodes).
- **Hardware:** Same EVO-X2 + Mac. No new infrastructure.

## Future Considerations (not v2)

Captured for v3+ plans:

- **Guests + recurring characters** (deferred per brainstorm scope decision).
- **Cast selection by topic-keyword scoring** (the spec's original
  `expertise_tags` mechanism; stub-only in v2).
- **Whisper-based quality gate** — auto-transcribe rendered audio, diff
  against `transcript` field, flag mismatches.
- **Source verification pass** — second `claude -p` call re-fetches each
  source URL and confirms `key_facts` actually appear. Catches Claude
  hallucinating sources.
- **Lint-feedback retry loop** — pipe lint errors back into a follow-up
  `claude -p` call. Brainstorm explicitly punted to "future considerations."
- **Speaker-chunked rendering** — original brainstorm's v2-of-rendering
  idea; would amortize warm-server cost across consecutive same-speaker lines.
- **Chapter markers** for Spotify timeline metadata.

## Documentation Plan

- Update the top-level README (currently absent; v2 is when one becomes
  worth writing). Cover:
  - How to bootstrap (`scripts/bootstrap-khazad.sh`)
  - Two-step workflow: `./prosody-script "topic"` then `./prosody-render
    episodes/<slug>/scene.json`
  - The `PROSODY_BUDGET` env var
  - How `characters/voices/` syncs to the render box
  - Where outputs land
  - The llama.cpp coexistence caveat
- Add `docs/notes/v2-learnings.md` after the first generated episode
  (companion to v1-learnings.md). Capture anything new the first run
  teaches us.

## Sources & References

### Origin

- **Brainstorm:** [`docs/brainstorms/2026-05-17-script-generation-and-cast-v2-brainstorm.md`](../brainstorms/2026-05-17-script-generation-and-cast-v2-brainstorm.md). Key decisions carried forward:
  - Full v2 bundle (script-gen + schema + linter + cast + voice refs)
  - 2 hosts, no guests
  - Single-pass `claude -p`; no retry on lint failure
  - Configurable cost cap, default $3
  - **Reversed during planning** (user feedback): the brainstorm decided
    on a unified `./prosody` entrypoint; the plan instead delivers two
    explicit commands (`./prosody-script` and `./prosody-render`). Reason:
    decoupling is easier to reason about and avoids argv heuristics.
  - **Added during planning** (user feedback): voice references live in
    the repo at `characters/voices/`, with a tar-over-ssh sync step in
    `prosody-render` before each run. Repo-relative paths in scenes.
  - **Added during planning** (user feedback): cast entries have both a
    `description` (physical/voice) and a `personality` (behavior/
    perspective) field, splitting the original spec's single
    `description`.
- **Original prosody spec / brainstorm:** [`docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md`](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md). The source for the scene schema shape, the dramabox-format.md scaffold, the research-prefix.md scaffold, the cast-from-topic.py sketch.
- **v1 listening learnings:** [`docs/notes/v1-learnings.md`](../notes/v1-learnings.md). The empirical source for the linter's prompt-grammar rule, the WPM screening criterion, and the acronym handling rule.

### Companion artifacts

- **v1 plan:** [`docs/plans/2026-05-17-001-feat-remote-render-pipeline-plan.md`](2026-05-17-001-feat-remote-render-pipeline-plan.md). Defines `prosody-render`, `lib/render-scene.py`, `lib/stitch.sh`, `lib/dramabox-server.py`, `scripts/bootstrap-khazad.sh` — all of which v2 reuses unchanged.
- **DramaBox spike writeup:** [`docs/spikes/dramabox-evox2.md`](../spikes/dramabox-evox2.md). The hardware-feasibility record; not directly v2-relevant but lists the workarounds (bnb symlink, soundfile shim) the v1 setup depends on.

### External references

- [Claude Code CLI v2.1.126 help output](file:///opt/homebrew/bin/claude) — verified pre-plan; flag set is locked.
- [LibriVox catalog](https://librivox.org/) — voice source for Phase 3.
- [DramaBox README §"Prompt Writing Guide"](https://github.com/resemble-ai/DramaBox#prompt-writing-guide) — verbatim source for `prompts/dramabox-format.md`.
- [JSON Schema draft-07 spec](https://json-schema.org/draft-07) — schema dialect.
- [ffmpeg loudnorm filter](https://ffmpeg.org/ffmpeg-filters.html#loudnorm) — unchanged from v1.

### Project tracker note

`seven-hills.local.md` still absent. This plan is Python + bash + Claude
CLI, no language-specific worker dispatch needed; running `/sht:setup`
would not improve execution.
