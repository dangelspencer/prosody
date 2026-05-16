# Prosody — Podcast Generator Brainstorm

**Date:** 2026-05-16
**Status:** Brainstorm complete; gating spike defined
**Spec:** Full spec provided inline at session start (paste into `docs/specs/prosody.md` when committing).

---

## What We're Building

`prosody` is a CLI tool that turns a short topic description into a multi-speaker
podcast episode:

```
topic → claude -p (research + script) → scene.json
       → DramaBox per-line render → wav segments
       → ffmpeg concat + loudnorm → episode.mp3
       → (optional) save-to-spotify upload
```

A detailed v1 spec exists. This brainstorm does **not** re-design the pipeline —
it scopes the *first* piece of work, which is a hardware feasibility spike for
DramaBox.

## Why a Spike First, Not v1

The spec is unusually concrete (schema, prompts, linter, stitching, manifest format
are all written out), so most "what" questions are answered. The one thing the spec
itself flags as gating is hardware compatibility:

- DramaBox is CUDA-first and uses a 4-bit bnb-quantized Gemma text encoder.
- Available hardware is the EVO-X2 (ROCm, gfx1151) and Mac Studio (Metal).
- Neither is CUDA. The spec's own "Build order" step 1 says: *"Validate DramaBox
  (or fallback TTS) on your hardware first... If neither runs cleanly, the rest is academic."*

If DramaBox doesn't run locally, ~70% of the spec (the prompt-format machinery,
gender-aware linter, voice cloning workflow, character manifest) becomes either
moot or significantly cheaper to discard. Building anything else first is
speculation against an unknown.

## Key Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Initial TTS strategy | Spike DramaBox; decide based on result | Spec is built around DramaBox capabilities (voice cloning, prompt-driven emotion). Worth one focused attempt before pivoting. |
| First deliverable | TTS spike only | Smallest possible bet. No pipeline code until the gating risk is resolved. |
| Voice references | Defer; use one throwaway reference for the spike | A LibriVox clip (or any clean 10s WAV) is enough to test cloning. Real cast sourcing waits until DramaBox is proven. |
| Spike target hardware | EVO-X2 (ROCm) first, accessed remotely via `ssh sdangel@172.16.1.61` | ROCm is semantically closer to CUDA than Metal. DramaBox is installed on that remote box, not vendored in this repo. |
| Spike success bar | Produces a wav AND audibly clones the reference voice | Matches the spec's own QA checklist. "Some audio" isn't enough — if cloning doesn't work, the character-library concept collapses anyway. |
| Render speed | Not a v0 gate | Slow renders are tolerable for a personal tool. Re-evaluate only if cloning works. |
| Fallback ordering | Decide after seeing the failure | Right next step depends on the failure mode (load error vs. slow vs. quality). Don't pre-commit. |
| DramaBox location | Lives on the remote render box, not in this repo | No submodule / vendoring. The repo will eventually shell out (SSH or HTTP) to invoke renders remotely. |

## Scope of the Spike

**In scope**
- SSH to `sdangel@172.16.1.61` and confirm DramaBox is installed / installable.
- Get `TTSServer` (or the equivalent ROCm-path entry point) to load on that box.
- Run the smoke test from the spec's "Reference audio QA" section: one prompt,
  one voice_ref, listen to output. Reference clip can be any clean ~10s WAV
  (e.g. a LibriVox snippet) — no real cast sourcing yet.
- Pull the resulting wav back to local; A/B compare against the reference clip;
  confirm it sounds like the same speaker.

**Out of scope**
- Any pipeline code (`render-scene.py`, `stitch.sh`, `generate-script.sh`, etc.)
- Character manifest, cast selection, schema validation, linter
- Show notes, upload, entrypoint script
- Sourcing 4 real voice references
- Running Claude script generation (`claude -p`)

## What "Done" Looks Like (Spike)

A short writeup committed to the repo (e.g. `docs/spikes/dramabox-evox2.md`) covering:

1. Whether DramaBox loaded on EVO-X2/ROCm, with steps or blockers
2. A smoke-test WAV at `spike/output/smoke.wav` and the reference at
   `spike/output/reference.wav` for comparison
3. A go/no-go recommendation for proceeding with DramaBox locally
4. If no-go: which fallback (Mac Studio, remote GPU, or different TTS) is
   recommended next, with reasoning

## Open Questions (Deferred — surface after spike result)

These are flagged now so they don't get lost, but none block the spike:

1. **Remote invocation model.** DramaBox lives on `sdangel@172.16.1.61`. The
   eventual pipeline needs a way to invoke renders there: plain SSH + rsync,
   a small HTTP service wrapping `TTSServer`, or something else. The spec's
   `render-scene.py` assumes in-process imports — that file's design changes
   once we know which transport we're using. Decide after the spike, when we
   know whether the warm-server model even survives the remote hop.
2. **`claude -p --json-schema` flag availability.** The spec assumes this CC
   feature exists and works as described. Verify before script-gen work begins;
   affects how strict `validate-scene.py` needs to be.
3. **`save-to-spotify` availability and auth.** Out of v1 scope, but worth
   confirming it exists/is installable before the upload step is planned.
4. **Cast `--explicit` mode.** Spec's `generate-script.sh` calls
   `cast-from-topic.py --explicit "$CAST"` but the example implementation
   doesn't accept that flag. Minor inconsistency to resolve when implementing.

## Resolved Questions

- *Should DramaBox be replaced upfront with a known-working TTS?* — No. Try
  DramaBox first; falling back is cheaper than over-engineering an abstraction
  we may not need.
- *Should voice references be sourced as part of v1?* — Not yet. Sourcing
  depends on TTS working at all.
- *Should we plan around remote GPU from day one?* — Partially. We're already
  remote-by-default (the EVO-X2 lives at `172.16.1.61`), but not paying for a
  rented H100. Pay-per-minute remote is a fallback path, not the primary plan.
- *How should DramaBox itself live in this repo?* — It doesn't. DramaBox is
  installed on the render box, not vendored. The repo holds only the
  orchestration code.
- *Fallback ordering if the EVO-X2 spike fails?* — Decide after seeing the
  failure mode. No pre-commitment.

## Why This Approach (vs. Alternatives Considered)

- **vs. "build the abstraction layer now"** — Premature. If DramaBox works,
  the abstraction is dead weight. If it doesn't, we'll know *which* alternative
  to target and can shape the interface around that one backend honestly.
- **vs. "rent an H100 now and move on"** — Doesn't answer whether this tool can
  live on the user's own hardware, which is a goal of the project ("standalone,
  no dependency on external infra").
- **vs. "build full v1 minus upload"** — Wastes effort on script-gen, linter,
  stitching, etc. if the render step turns out to be unworkable. The spec's own
  build order says to do the spike first.
