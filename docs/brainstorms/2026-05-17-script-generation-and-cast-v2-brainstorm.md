# Script Generation, Real Cast, and Lint Gating (v2) — Brainstorm

**Date:** 2026-05-17
**Status:** Brainstorm complete; ready for `/sht:plan`
**Builds on:**
- [v1 pipeline plan](../plans/2026-05-17-001-feat-remote-render-pipeline-plan.md) (`./prosody-render <scene>` works end-to-end)
- [v1 listening learnings](../notes/v1-learnings.md) (prompt-format rule, voice-ref cadence, acronym pronunciation)
- [Original prosody brainstorm](2026-05-16-prosody-podcast-generator-brainstorm.md) (the source spec for everything below)

---

## What We're Building

The "fully Claude-generated episode with real voices" milestone. One bash
command — likely `./prosody "<topic description>"` — should:

1. Pick a cast for the topic (deterministic, scored)
2. Have Claude research the topic via web_search/fetch
3. Have Claude write a `scene.json` matching a JSON Schema
4. Validate the scene against schema + linter rules
5. Hand the scene to the existing v1 render+stitch pipeline
6. Produce an `episode.mp3` whose script is sourced and whose audio has
   clean prompt-format

Five concrete modules go from "nothing" to "working" in this plan:

| Module | Purpose |
|---|---|
| `schemas/scene.schema.json` | The contract Claude writes against. Locked down via `claude -p --json-schema`. |
| `lib/validate-scene.py` | Runtime checks the schema can't enforce (referential integrity, voice_ref existence). |
| `lib/lint-dramabox.py` | Hard rules from `docs/notes/v1-learnings.md` §1 (prefix grammar, acronym warnings). |
| `lib/generate-script.sh` | The `claude -p` invocation: cast injection, system prompts, budget caps, schema. |
| `characters/manifest.json` + `characters/voices/*.wav` | The real-voice cast. 2 hosts for v2. |

Plus glue: `lib/cast-from-topic.py` (trivial in v2 since there are no guests
to score yet) and `prompts/{research-prefix,dramabox-format}.md` (the two
system-prompt files from the original spec).

## Scope

| | In | Out |
|---|---|---|
| Script generation | One-pass `claude -p` call: research + write in a single invocation, `--json-schema` enforced | Two-pass research/write split; cached research |
| Schema | Full draft-07 JSON Schema from the original spec; `validate-scene.py` semantic checks | Schema evolution beyond v1; partial-validation modes |
| Linter | The prompt-format rules from v1-learnings + the original spec's lint rules | LLM-based linting; auto-fix |
| Retry on lint failure | Fail loudly; user re-runs | Auto-retry loops |
| Cast | 2 hosts (just hosts, no guests yet) | Guests; recurring characters; multi-cast episodes |
| Voice references | LibriVox as the default source; WPM-screened (per v1-learnings §2) | Recorded voices; synthetic seeds; LoRA fine-tunes |
| Show notes | Yes — the mechanical `show-notes.sh` from the original spec is cheap and ships with this plan | Richer LLM-written show notes |
| Upload | No — still out of v1/v2 | save-to-spotify integration |
| Episode regression / quality gate | No — manual audible check stays the gate | whisper.cpp transcript diff |

## Key Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Bundle vs split | Full v2 in one plan | Each module is useless without the others — script-gen needs a cast, the cast needs voice refs, the linter encodes rules the prompt teaches Claude. Splitting just makes us build placeholder scaffolding. |
| Cast size | 2 hosts, no guests | YAGNI on guest selection until we actually want a guest episode. Schema and code paths are extension-friendly. |
| Voice source | Default LibriVox, leave the door open | Largest variety + zero legal risk + lets us screen for podcast-paced delivery (the v1 cadence problem). User wants this open in case they prefer self-recording or synthetic seed when we get there. |
| WPM criterion | New character-sourcing requirement | v1-learnings §2: voice ref dominates cadence. Target ~150–180 WPM for natural podcast pacing. Reject otherwise-clean clips that read slow or rushed. |
| Pass shape | Single `claude -p` (research + write in one call) | Matches the original spec; one budget cap; lowest complexity. Re-runs re-pay research cost — acceptable, the lint+schema gate keeps re-runs rare. |
| Lint failure handling | Fail loudly; no retry | Each `claude -p` call costs $1–3; baked-in retries can compound invisibly. User sees the lint errors, edits prompts, re-runs. |
| Cast selection | Trivial "all active hosts" for v2; defer scoring to when guests land | With 2 hosts and no guests, the keyword-scoring algorithm from the spec has nothing to score against. Stub the API; keep the deterministic-cast property. |
| Linter implementation | Rule-based Python, not LLM | The original spec already specified this; v1-learnings sharpened the rules. Runs in ms, zero ongoing cost. |
| Schema validation | `claude -p --json-schema` structural + `validate-scene.py` semantic | Two-layer: schema catches structural drift; semantic checks catch cross-reference violations (speaker IDs, voice_ref paths). |
| Show notes | Yes, mechanical `jq`-based generation as part of this plan | Cheap; deterministic; useful even before publish. Matches original spec sketch. |

## Why This Approach (vs. Alternatives Considered)

- **vs. "linter + schema only first, script-gen later"** — Leaves the
  audible quality identical to v1 (broken cadence, fragile prompts). Doesn't
  move the project forward in a way the user can hear.
- **vs. "characters first, script-gen separately"** — Real voices alone would
  improve audible quality, but writing scripts by hand against them is the
  exact friction this project exists to remove. Half-measure.
- **vs. "include guests now"** — More voice sourcing time without much
  payoff for the first generated episode. Two-host shows are perfectly fine.
- **vs. "two-pass script-gen with cached research"** — Premature
  optimization. We don't yet know how often we re-run with the same topic.
  Add caching after we feel the pain.

## Encoded Rules (from v1-learnings)

Both the system prompt (`prompts/research-prefix.md`) AND the linter
(`lib/lint-dramabox.py`) must encode the same rules, learned from listening
to the v1 episode:

1. **Prompt prefix grammar.** Every line's `prompt` must open with either:
   - `A (man|woman) speaks [adverb],` — the safe canonical form, OR
   - `(He|She|They) {verb}[ ,]` — pronoun + verb works for any verb.
   No `A {gender} {non-speaks-verb}` forms (these vocalize the prefix).
2. **Acronym/jargon handling.** Bare lowercase acronyms (`ffmpeg`, `jq`,
   `json`, etc.) in line `prompt`s get warned by the linter. The system
   prompt teaches Claude to spell phonetically (`"F F M peg"`) or
   substitute natural-language equivalents.
3. **Voice-ref cadence criterion.** Documented in
   `characters/manifest.json`'s voice-sourcing guidance: prefer clips at
   ~150–180 WPM with steady tempo.

## Open Questions (carry into `/sht:plan` as research/implementation tasks)

1. **`claude -p --json-schema` flag availability.** Research task for the
   first phase of the plan. Verify the flag exists and respects the schema.
   If not, fallback is in-prompt schema spec + post-hoc JSON Schema validation.
2. **Specific LibriVox readers.** Implementation activity during plan
   execution. Procedure: browse catalog → find clean readers at ~150-180 WPM
   → trim 12-15 s → convert to 24 kHz mono → smoke-test clone quality on
   DramaBox before adding to manifest.
3. **Show notes file name.** Default to `episodes/<slug>/show-notes.md` per
   the original spec unless the plan finds a reason to change.
4. **`cast.json` intermediate file.** With only 2 hosts and no scoring,
   leaning toward dropping it for v2 and reviving it when guests land.
   Confirm during plan.

## Success Criteria

A user can run:

```bash
./prosody "agent harnesses in May 2026 tips and tricks"
```

…and within ~30 min get a playable `episode.mp3` whose:
- Script was researched by Claude (web sources cited in `show-notes.md`)
- Cast is the two real hosts from `characters/manifest.json`
- Audio has no prefix vocalizations (linter caught any violations)
- Cadence sounds reasonably podcast-paced (voice refs were WPM-screened)

The user does **not** need to:
- Hand-write a `scene.json`
- Manually pick voice references per line
- Worry about which prompt prefixes are safe (linter enforces)

The user MAY need to:
- Re-run with a different topic if `claude -p` produces a thin script
- Edit `prompts/research-prefix.md` if Claude's tone is wrong
- Re-listen and accept the audible quality (no automatic gate)

## Why This Approach Is Worth the Size

Three independent v1 findings drive this plan to its size:

1. **The cadence is wrong.** That's a voice-sample problem, not fixable
   without real refs.
2. **The prompt format is fragile.** Without the linter, every hand-written
   scene is one careless verb away from a vocalized prefix.
3. **Hand-writing scenes is friction.** The whole point of `prosody` is
   "give it a topic, get an episode."

All three are on the table. Solving any one of them in isolation would
leave the other two ugly. Solving all three together is the smallest plan
that makes the project recognizably what the original brainstorm
described.

## Risk Notes (carry into the plan)

- **`claude -p --json-schema` may not exist as specified.** Plan-time
  verification needed. Fallback: structured output + Python schema validation.
- **LibriVox sourcing is harder than it looks.** Many readers are great
  but read at audiobook pace (130 WPM), not podcast pace (160+). Allocate
  real time to listening through samples.
- **The linter and the system prompt can drift.** Both must encode the
  same rules. Worth a "shared rules" file imported by both, or careful
  cross-referencing.
- **Cost ceiling per episode is a real number.** $3 cap × N test runs
  while we iterate on the system prompt could add up. Use cheap test
  topics during plan execution (e.g. "what is a pencil").

---

## Resolved Questions (from this brainstorm)

- *Scope of this chunk?* — Full v2 (script-gen + schema + linter + cast + voice refs)
- *How many characters?* — 2 hosts, no guests yet
- *Voice source?* — LibriVox default; leave open in plan if user finds another path during execution
- *Pass shape?* — Single `claude -p` call
- *Retry on lint failure?* — No; fail loudly
- *Cost ceiling?* — Configurable via env var or flag; default `$3` per script-gen call
- *CLI shape?* — Unified `./prosody <topic-or-scene>` with mode detection. If the arg ends in `.json` and exists on disk, treat as a scene path and run render+stitch only. Otherwise, treat as a topic string and run the full flow (script gen → render → stitch).
