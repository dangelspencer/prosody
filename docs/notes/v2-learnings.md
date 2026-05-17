# v2 listening learnings

Empirical findings from the first Claude-generated episode rendered through
the v2 pipeline (`what is a pencil`, 2026-05-17). Companion to
[`docs/notes/v1-learnings.md`](v1-learnings.md).

Source: `episodes/2026-05-17-what-is-a-pencil/episode.mp3`, transcribed
with `whisper` (base model) and cross-referenced line-by-line against
[`episodes/2026-05-17-what-is-a-pencil/scene.json`](../../episodes/2026-05-17-what-is-a-pencil/scene.json).

---

## 1. Pronoun-verb openers leak stochastically; canonical form is the only fully reliable one

**Finding.** v1-learnings §1 claimed `(He|She|They) <verb>,` openers were
safe (`He explains`, `She laughs` rendered cleanly in the v1 episode). The
v2 pencil episode contradicts that across multiple identical-opener uses.

Line-by-line audit of pencil-episode openings, mapping the prompt prefix
to what whisper transcribed:

| Opener form | Uses (line #s) | Result |
|---|---|---|
| `A (man\|woman) speaks [adverb],` | 0, 1, 5, 7, 11 | clean **5/5** |
| `He explains,` | 3, 13 | clean **2/2** |
| `He pauses,` | 9, 15 | clean **2/2** |
| `She laughs,` | 2, 4, 10 | clean **3/3** |
| `She speaks skeptically,` | 14 | clean **1/1** |
| `She pauses,` | 6, 12, 16 | clean **1/3** — leaked at lines 12 and 16 ("Jean Trian so pauses", "Impouses") |
| `She speaks with curiosity,` | 8 | **leaked 1/1** ("The Accuriosity with Curiosity") |
| `He laughs,` | 17 | inconclusive — whisper picked up garbled text before the dialogue, but the audio might have been silence/hallucination |

**Key observation: stochasticity, not categorical badness.** `She pauses,`
rendered cleanly at line 6 and leaked at lines 12 and 16 — same exact
opener, same voice, same model, different outcomes. This means the rule is
not "this form is safe, this form isn't"; it is "non-canonical openers
have a non-zero leak rate, and the leak rate appears different for the two
voices."

**Possible co-factor: female voice cloning has a higher leak rate.** All
three confirmed leaks (and the inconclusive one) were on Alice's voice.
None of Ben's openers leaked. With only one episode of data, this could
be coincidence with `host_alice.wav` specifically (the bundled
`female_american.wav` sample), or it could be a model-side asymmetry.
Worth watching across the next 2-3 episodes before drawing a conclusion.

**Rule.** Opening speaker-description prefixes are locked to the canonical
form. The pronoun-verb form is deprecated as an *opener*; varying the
adverb inside the canonical shape covers the same range:

| Form | Status |
|---|---|
| `A (man\|woman) speaks [adverb],` | ✅ only fully reliable opening prefix; required by linter |
| `(He\|She\|They) <verb>,` as opener | ⚠️ warned by linter; works most of the time but not always |
| Any other form as opener | ❌ rejected by linter |

The adverb slot is where stylistic range lives — `warmly`, `calmly`,
`dryly`, `thoughtfully`, `skeptically`, `with curiosity`, `with a laugh`,
`with a sigh`, `after a moment`, `under his breath`. Claude is instructed
to vary the adverb to match the line's intent.

**Mid-line directions still allowed (weaker data).** Between quoted
sections, action directions like `She continues,` / `He chuckles,` /
`She pauses,` appear to render cleanly — whisper picked up zero
mid-line leaks in the pencil episode. But "appears to render cleanly"
is a weaker claim than "rendered cleanly across N independent uses,"
because brief mid-line utterances are exactly what whisper is most
likely to drop. Listen carefully for these on the next episode before
relaxing the canonical-only rule to apply only to openers.

**Implications.**

1. `prompts/dramabox-format.md` and `prompts/research-prefix.md` must
   teach the canonical-only rule for openers.
2. `lib/lint-dramabox.py` rule R1 must enforce canonical-only opener
   (error if not canonical); the previously-allowed `(He|She|They)
   <verb>,` opener becomes a warning.
3. `characters/manifest.json` `prefix_examples` must drop pronoun-verb
   openers — Claude mimics these directly.
4. `scenes/hello-prosody.json` must be migrated to canonical openers
   too, so the smoke-test scene self-validates against the tightened
   linter.

---

## 2. The structural pattern from v1 holds: the linter is the safety net, not the prompt

**Finding.** The pencil scene's `prompts/research-prefix.md` v1 explicitly
allowed `(He|She|They) <verb>,` as an opener, and Claude *did* mostly
follow the rule — only 12 of 18 lines used a pronoun-verb opener; 5 used
canonical (matching the prompt's bias toward canonical when in doubt).
The leaks all came from lines where Claude used the allowed-but-unsafe
form.

**Implication.** Even with crystal-clear prompt rules, Claude will use
*any* form the prompt explicitly authorizes some of the time. The only
way to avoid a class of failure is to forbid it at lint time, not just
discourage it in the system prompt. Confirms the v2 plan's design
choice to have both the prompt and the linter encode the rules.

---

## 3. Whisper as a cheap quality gate is viable

**Finding.** `whisper episode.mp3 --model base --language en` produced a
transcript in ~2 minutes on the M3 Mac (FP32 CPU; not even using ANE/MPS),
clear enough to identify every prefix leak when diffed against the
scene.json transcript fields.

**Implication.** Even though v2's brainstorm punted whisper-based quality
gates to v3, a *manual* whisper run is already cost-effective for
diagnosing audio-vs-script mismatches. Worth scripting up in a v3 plan as
`lib/transcribe-and-diff.py` — compare whisper output line-by-line against
`scene.lines[].transcript`, flag mismatches with a Levenshtein threshold.

---

## Open questions (don't resolve here)

- **Is the female-voice leak rate a `host_alice.wav` artifact or a
  systemic asymmetry?** Re-run with a different female voice reference
  (real LibriVox sourcing per Phase 3) to disentangle.
- **Are mid-line directions truly leak-free or is whisper just missing
  brief utterances?** Listen carefully to one full episode where the
  scene has many mid-line directions before extrapolating.
- **Does the canonical-only rule narrow Claude's voice-acting range
  unhelpfully?** Watch for "every line sounds the same" — if the adverb
  slot isn't expressive enough on its own, we'd revisit.
