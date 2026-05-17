# Spike: DramaBox on EVO-X2 (ROCm/gfx1151)

**Date:** 2026-05-16 → 2026-05-17
**Plan:** [2026-05-16-001-spike-validate-dramabox-on-evo-x2-rocm-gfx1151-plan.md](../plans/2026-05-16-001-spike-validate-dramabox-on-evo-x2-rocm-gfx1151-plan.md)
**Brainstorm:** [2026-05-16-prosody-podcast-generator-brainstorm.md](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md)

## Result

**Go — with coexistence caveat.** DramaBox renders an audibly-cloned wav on the
EVO-X2 (AMD Strix Halo / gfx1151) running ROCm 7.2.0. The full pipeline (4-bit
Gemma text encoder → DiT diffusion → audio VAE → vocoder) executes correctly
and the cloning quality is good per audible A/B test. `llama-server` (Qwen3.6-35B)
running on the same box stays up throughout, but its inference latency
degrades ~15× (0.3s → 4.5s) for ~60s during DramaBox model load + early
diffusion before recovering to baseline.

For our bursty, personal-use podcast generation workflow this is acceptable.
For any scenario requiring continuous low-latency llama-server traffic, it
would be a real concern.

## What worked

| Step | Outcome |
|---|---|
| ROCm 7.2.0 + gfx1151 native PyTorch | torch 2.10.0+rocm7.13 nightly from `rocm.nightlies.amd.com/v2/gfx1151/` loads; `torch.cuda.is_available()` true; device reports as `Radeon 8060S Graphics`. |
| bitsandbytes 4-bit on gfx1151 | After symlinking `libbitsandbytes_rocm72.so → libbitsandbytes_rocm83.so`, `python -m bitsandbytes` reports SUCCESS! Live NF4 round-trip on gfx1151 produced mean abs err 0.0732 (within the expected 0.04–0.1 NF4 band). |
| DramaBox install in venv | DramaBox cloned (commit `d537297`), `requirements.txt` patched to drop `torch==2.8.0` / `torchaudio==2.8.0` pins, the rest installed cleanly without touching system Python or ROCm. |
| Model weights pre-staged | `python -m src.model_downloader` pulled 16.5 GB of weights into `~/spike/hf/.cache/dramabox/` in 47m 39s. Both `ResembleAI/Dramabox` and `unsloth/gemma-3-12b-it-bnb-4bit` are public; no `HF_TOKEN` required. |
| `TTSServer` instantiation | 14.8s warm load on the second run (17.4s first run before MIOpen tuning cache warmed). |
| 30-step diffusion on gfx1151 | 63s for the DiT denoise loop. |
| Audio VAE + vocoder | 67s decode on the warmed run (149s first run, before MIOpen autotune cache hit). |
| **Audible voice cloning** | Output sounds clearly like the reference voice. This is the spike's actual success bar. |
| llama.cpp service continuity | `llama-server` kept serving the entire time; baseline 0.30s response held before and after the render. |

## What didn't

| Issue | Workaround applied | Long-term fix |
|---|---|---|
| bnb v0.49.2's version detector parses torch's nightly HIP string `7.13.26183` into a phantom `libbitsandbytes_rocm83.so` that doesn't exist in the wheel. Import emits a fatal-looking traceback and `bitsandbytes.functional.*` calls then crash. | One-line symlink: `ln -sf libbitsandbytes_rocm72.so libbitsandbytes_rocm83.so`. The rocm72 binary ABI-loads under torch's bundled 7.13 SDK because ROCm minor versions are C-ABI-stable. | Upstream bnb fix or a wheel built against `rocm713`. Track for v1 setup script. |
| `torchaudio.save()` in nightly torchaudio routes through `torchcodec`. `pip install torchcodec` succeeds but `libtorchcodec_core6.so` fails to load: `undefined symbol: torch_from_blob` — torchcodec's lib was compiled against an older torch ABI. Audio generates correctly in memory but never hits disk. | Monkey-patched `torchaudio.save` → `soundfile.write` (`soundfile` is already a DramaBox dep; pure-Python, no FFmpeg dependency). | Wait for torchcodec to ship a build that matches torch 2.10+rocm7.13, or use soundfile permanently in the v1 orchestration layer. |
| `MIOpen(HIP): Warning [IsEnoughWorkspace] [EvaluateInvokers] Solver <GemmFwdRest>, workspace required: …, provided ptr: 0 size: 0` repeated during decode. | None — non-fatal kernel workspace hints. Output is correct, just non-optimal. | Likely improves when MIOpen's tuning cache fully populates over more runs. |
| First-run decode took 149s; second-run decode 67s. Same hardware, same prompt. | None — MIOpen autotuning warm-cache effect. | The first inference on each new prompt shape pays the autotune cost. Worth caching `~/.config/miopen/` between runs and across machines if reproducibility matters. |
| `rocm-smi --showmeminfo vram` on Strix Halo showed only llama.cpp's 28 GB allocation, not DramaBox's additional ~14 GB. APU unified-memory allocations via HSA/GTT aren't reported the same way as dGPU VRAM. | Use the smoke log's own per-module VRAM prints (`Gemma 4-bit loaded: 7.8GB VRAM`, `Transformer: 6.6GB VRAM`). | If v1 needs accurate live VRAM telemetry, sample `torch.cuda.memory_allocated()` from inside the Python process instead. |

## Environment

| | |
|---|---|
| Host | `khazad` |
| OS | Ubuntu 24.04.3 LTS (Noble), kernel 6.17.0-1017-oem |
| CPU | AMD RYZEN AI MAX+ 395 |
| GPU | Radeon 8060S Graphics (gfx1151) — 96 GB VRAM partition |
| System RAM | 30 GB (BIOS-partitioned alongside the 96 GB VRAM) |
| ROCm | 7.2.0 (system) |
| Python | 3.12.3 |
| torch | 2.10.0+rocm7.13.0a20260513 (TheRock gfx1151 nightly) |
| bitsandbytes | 0.49.2 with `rocm72.so` symlinked as `rocm83.so` |
| transformers | 4.57.6 |
| accelerate | 1.13.0 |
| DramaBox | commit `d537297` (May 16 2026) |

Full `pip freeze` at [`spike/freeze.txt`](../../spike/freeze.txt) (116 packages).

## Telemetry

### Render timings (Tier 1: `bnb_4bit=True`, `compile_model=False`, all-GPU)

| Phase | First run | Second run | Notes |
|---|---|---|---|
| TTSServer init total | 17.4s | 14.8s | Filesystem cache warmer on second run |
|   PromptEncoder (Gemma) | 5.7s | – | Includes 4-bit dequant of 2 shards |
|   AudioConditioner | 0.0s | – | Lazy / minimal |
|   Transformer (DiT) | 11.2s | 7.0s | – |
|   AudioDecoder | 0.4s | – | – |
| Voice ref load | 15.3s | – | – |
| Prompt encode (Gemma forward) | 4.95s | – | – |
| Denoise (30 DiT steps) | 62.08s | 63.46s | ~2.1s/step on gfx1151 |
| Decode (audio VAE + vocoder) | 149.32s | 66.98s | MIOpen tuning warmed between runs |
| **Total render** | **~249s** | **137.35s** | for 10.2s of generated audio |

For reference: the DramaBox README cites ~2.5s/generation on H100 warm. Our
warmed run is **~55× slower** than H100. For a personal-use, infrequent
workflow this is fine; for production it isn't.

### llama.cpp coexistence latency

41 polls of `localhost:8080/v1/completions` (16-token fixed prompt) every 5s
during the second smoke run. Baseline ~0.30s.

| Window | Latency range | Behavior |
|---|---|---|
| Pre-render (samples 1-4) | 0.295 – 0.316s | Baseline |
| During DramaBox load + early diffusion (samples 5-15) | 1.80 – 4.53s | Significant regression — **~15× baseline** |
| Late diffusion + decode (samples 16-20) | 0.32 – 0.88s | Recovery |
| Post-render (samples 21-41) | 0.296 – 0.387s | Back to baseline |

`llama-server` itself never crashed or dropped a request. Post-render health
check: 0.301s, identical to baseline.

### Reference + generated audio

- [`spike/output/reference.wav`](../../spike/output/reference.wav) — 13.04s, 24 kHz mono, the bundled `male_old_movie` sample from `DramaBox/assets/voices/`
- [`spike/output/smoke_t1.wav`](../../spike/output/smoke_t1.wav) — 10.2s, generated 2026-05-17

### Disk impact

- HF cache: 16.5 GB at `~/spike/hf/.cache/dramabox/`
- venv: ~6 GB (mostly torch+rocm-sdk+triton wheels)
- Total: ~22 GB added to the EVO-X2's `/` filesystem (828 GB still free post-run)

## Recommendation

### Proceed to v1 implementation

The Tier-1 config (`bnb_4bit=True`, `compile_model=False`, all-GPU) is the
target for v1 rendering. It works, the quality is good, and the operational
footprint is manageable.

### v1 setup tasks blocked by spike findings

1. **Codify the bnb symlink workaround** — a one-line setup step in whatever
   script provisions the render box. Track upstream bnb for a real fix.
2. **Decide on the audio-save path** — either pin a torchcodec build that
   matches our torch nightly (when one exists), or write the v1 orchestration
   layer to call `soundfile.write` directly (skipping `torchaudio.save`
   entirely). The latter is simpler and removes a brittle dependency.
3. **Plan around the render latency** — at ~14× audio length on this hardware,
   a typical 16-line, 2-3 minute episode could take ~30-45 minutes of compute.
   This makes the brainstorm's deferred speaker-chunked-rendering v2 idea
   somewhat more attractive, since it would reduce the total render count.
4. **Decide the remote-invocation transport** — the open question from the
   brainstorm. Now that we know `TTSServer` warm-load is ~15s and per-render
   wall-clock is ~2 min, we can choose between (a) one SSH-shell-per-episode
   that reuses a warm server, or (b) a small HTTP service on `khazad`
   wrapping `TTSServer.generate_to_file`. The HTTP option is much friendlier
   to the warm-server model.

### llama.cpp coexistence guidance

Bursty workloads (generate-an-episode-on-demand) are fine — the 60s degradation
window is acceptable. If anything ever needs llama-server's full latency during
a render, schedule explicit coordination (pause llama-server, render, restart),
which would only matter if the use case shifts to continuous concurrent serving.

### What's *not* recommended

- **Don't upgrade ROCm to 7.2.3+ for marginal BF16 perf.** Working stack is
  more valuable than benchmarked speedups; llama.cpp is happy on 7.2.0.
- **Don't pursue `bnb_4bit=False`.** It would require downloading and
  maintaining a separate bf16 Gemma checkpoint (~24 GB), and the NF4 path
  is empirically producing audibly-good output. Save the disk + complexity.
- **Don't enable `compile_model=True` yet.** torch.compile + Triton on ROCm
  gfx1151 is documented as still rough; the spike's per-line time is
  tolerable without it. Revisit if/when `torch.compile` on ROCm matures.

## Two workarounds the v1 setup script must apply

```bash
# 1. bnb symlink so v0.49.2's version detector finds a compatible binary
cd "$VENV_DIR/lib/python3.12/site-packages/bitsandbytes"
ln -sf libbitsandbytes_rocm72.so libbitsandbytes_rocm83.so

# 2. Use soundfile.write directly in v1 orchestration; do not rely on
# torchaudio.save until torchcodec ships a build matching torch 2.10+rocm7.13.
```

The spike script itself ([`spike/smoke_t1.py`](../../spike/smoke_t1.py)) shows
the in-process monkey-patch pattern as a reference.
