# v2 implementation status

Companion to [`docs/plans/2026-05-17-002-feat-script-generation-and-cast-v2-plan.md`](../plans/2026-05-17-002-feat-script-generation-and-cast-v2-plan.md).
Built phases 1, 2, 5, 6, 7, 8, 9, 10 in code. Phases 3 (LibriVox sourcing)
and 11 (end-to-end acceptance run) are user-driven and outstanding.

## What's runnable today

```bash
./prosody-script "what is a pencil"
# → episodes/2026-05-17-what-is-a-pencil/scene.json
# → episodes/2026-05-17-what-is-a-pencil/show-notes.md

./prosody-render episodes/2026-05-17-what-is-a-pencil/scene.json
# → episodes/2026-05-17-what-is-a-pencil/episode.mp3
```

Both entrypoints exist and chain together. The first issues a `claude -p`
call with the schema, the prompts, and the cast injected; the second
syncs `characters/voices/` to khazad and runs the v1 render+stitch flow
unchanged otherwise.

## Cost cap

`PROSODY_BUDGET` env var caps the `claude -p` call. Default `$3`.

```bash
PROSODY_BUDGET=1 ./prosody-script "what is a pencil"
```

## What's outstanding (your work)

1. **Phase 3 — real LibriVox voices.** Placeholder voices are the bundled
   DramaBox samples (host_alice ← female_american.wav, host_ben ←
   male_old_movie.wav). Real podcast quality requires WPM-screened LibriVox
   clips per the plan's Phase 3 procedure (`characters/voices/host_*.wav`
   replaced, `wpm_measured` filled in inside `characters/manifest.json`).

2. **Phase 11 — end-to-end acceptance run.** Pick a real topic, run
   `./prosody-script "<topic>"` then `./prosody-render`. Listen on headphones.
   Capture findings in `docs/notes/v2-learnings.md` (companion to
   v1-learnings.md).

3. **Verify `claude -p` JSON wrapper shape.** The script extracts the
   structured scene with a probe that tries `.result` first (string- or
   object-valued), then `.structured_output`, then the whole payload. If
   the first call fails with a JSON-parse error, inspect
   `episodes/<slug>/claude-raw.json` and patch `lib/generate-script.sh`
   accordingly.

## Open follow-ups discovered during implementation

- The render-scene.py internal `_validate()` is now duplicative with
  `lib/validate-scene.py`. They check overlapping things; consolidating
  is cheap and would prevent drift. Defer until we hit a divergence.

- Acronym warnings in the linter include `cli`, `sql`, `http`, `https`,
  `url`, `sdk`, `gpu`, `cpu`, `ram`, `ssh` in addition to the plan's
  list. These all share the same vocalize-as-word failure mode; widening
  the warning set is free.

- The schema's `minItems: 3` on `sources` may bite on terse topics. If a
  real run fails on this, lower to 2 — load-bearing only inside the
  schema file.
