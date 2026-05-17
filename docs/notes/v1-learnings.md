# v1 listening learnings

Empirical findings from rendering `scenes/hello-prosody.json` against DramaBox
on the EVO-X2. These shape the next plans (DramaBox prompt linter, character
library, script generation) but didn't require any v1 pipeline changes.

Source: first end-to-end run, 2026-05-17 — see
[`docs/plans/2026-05-17-001-feat-remote-render-pipeline-plan.md`](../plans/2026-05-17-001-feat-remote-render-pipeline-plan.md).

---

## 1. Prompt prefix vocalization (DramaBox prompt-format rule)

**Finding.** In the first run, the line whose prompt opened with
`"A woman responds with curiosity, ..."` rendered with that prefix
**vocalized as part of the audio** — the listener heard "A woman responds with
curiosity, So how does this actually work?". Three other lines that opened
with `"A man speaks warmly,"`, `"He explains,"`, and `"She laughs,"` rendered
cleanly with no prefix leak.

**Rule.** Speaker-description prefixes outside the quoted dialogue are
metadata, but only a narrow grammar reliably stays out of the audio:

| Form | Behavior | Examples |
|---|---|---|
| `A {gender} speaks [adverb],` | Safe — DramaBox's canonical form, present in its own README examples. | `A woman speaks warmly,` · `A man speaks calmly,` · `A woman speaks with curiosity,` |
| `{Pronoun} {verb},` | Safe — works for any verb, including non-speaking ones. | `He explains,` · `She laughs,` · `He pauses,` · `She continues,` |
| `A {gender} {non-speaks verb},` | **UNSAFE** — gets vocalized. | `A woman responds with curiosity,` · `A man explains,` · `A woman whispers,` |

**Why this asymmetry probably exists.** DramaBox is fine-tuned on the LTX-2.3
audio branch; "A woman speaks" / "A man speaks" almost certainly appear at
high frequency in its training data as scene-description tokens. Other
`"A {gender} ..."` openers fall outside the learned-metadata distribution and
the model treats them as regular text to read.

**Implications.**

1. The v2 DramaBox prompt linter (brainstorm spec §"DramaBox prompt linter")
   should encode this as a hard rule: line prompts must start with either
   `^A (man|woman) speaks` or `^(He|She|They)` (followed by a verb +
   optional adverb). Other openers fail the lint.
2. `characters/manifest.json` `prefix_examples` arrays should all conform.
   Anyone adding a character should sanity-check their examples against
   this rule before committing.
3. The Claude script-generation system prompt
   (`prompts/research-prefix.md` in the brainstorm sketch) must say
   *exactly* this — not just "stay within prefix_examples" but the specific
   grammar.

---

## 2. Voice reference dominates speaking cadence, not just timbre

**Finding.** `male_old_movie.wav` (the bundled DramaBox sample, vintage style)
produced a host who spoke slowly and somewhat declamatorily.
`female_american.wav` produced a faster, more conversational delivery. The
prompts themselves used similar verb-types and lengths; the cadence
difference tracks the reference, not the prompt.

**Rule.** When DramaBox clones a voice from a reference WAV, it clones
**delivery pacing** in addition to **timbre**. The reference's tempo carries
into the generated audio.

**Implications.**

1. The character-library voice-sourcing plan (brainstorm spec §"Sourcing
   voice samples") needs an extra criterion beyond "clean timbre, 10+ s":
   the reference should already deliver at podcast pace
   (~150–180 WPM is the typical range). A reference that's already slow
   or already fast bakes that into the character.
2. The brainstorm's "Reference audio QA" checklist should add a step:
   *measure or eyeball the reference's WPM before adding to the manifest.*
3. If the reference has variable cadence within itself (some words drawled,
   others rushed), the cloned voice may inherit that inconsistency.
   Prefer clips where the reader has a steady tempo.

---

## 3. Acronyms and jargon pronounce as words, not letters

**Finding.** Line 3 contained the word `"ffmpeg"` in the dialogue. DramaBox
pronounced it as a single phonetic word ("eff-em-peg" or similar), not as a
spelled-out acronym ("F-F-M-peg"). For the same reason, anything like `JSON`,
`API`, `MP3`, or `LLM` would likely render as words rather than letter
sequences.

**Rule.** TTS systems trained on natural-language audio data don't have a
reliable "spell this acronym" mode. Letter-by-letter pronunciation requires
explicit phonetic spelling in the input text.

**Implications.**

1. The Claude script-generation system prompt
   (`prompts/research-prefix.md`) should include a rule: spell acronyms
   phonetically when the show should pronounce them letter-by-letter, or
   substitute a natural-language equivalent when possible.

   Examples:
   - `ffmpeg` → `"F F M peg"` (letter-by-letter) or `"a stitching tool"`
     (natural-language sidestep)
   - `JSON` → `"jay-son"` if you want "jay-sahn", or `"the JSON format"`
     with `"J S O N"` for spelled
   - `API` → `"A P I"` (the model interprets the spaces as letter breaks)
   - `LLM` → `"L L M"`
   - `MP3` → `"M P three"` (the digit can stay numeric)

2. The v2 lint pass could flag bare lowercase acronyms (e.g. `ffmpeg`,
   `jq`, `bc`) in line `prompt`s as a warning, since these are almost
   always going to come out wrong. False positives are fine — they're
   warnings, not errors.

3. As a quality-gate option for v2: run whisper.cpp on the rendered audio
   and diff against `transcript` field. Acronym mispronunciations would
   show up immediately as transcription mismatches.

---

## Open question (don't resolve here)

DramaBox's prompts mix two grammars — the prefix grammar (rule 1 above) and
the dialogue grammar (the actual spoken text). The line `transcript` field
captures the dialogue text only. There's no field that captures the *intended*
delivery pacing. If we ever want to express "fast banter here" vs. "slow
emphasis here" as a script-level instruction (separate from the speaker
description), we'd need a new scene-schema field — possibly a `pace` tag per
line. Worth thinking about when designing the v1 scene-schema plan; not
needed for current renders.
