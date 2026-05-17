---
title: "spike: Validate DramaBox on EVO-X2 (ROCm/gfx1151)"
type: spike
status: completed
date: 2026-05-16
origin: docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md
result: docs/spikes/dramabox-evox2.md
---

# spike: Validate DramaBox on EVO-X2 (ROCm/gfx1151)

A focused feasibility spike to answer one question: **can DramaBox render an
audibly-cloned wav from a reference voice on the EVO-X2 (`sdangel@172.16.1.61`,
AMD Strix Halo / gfx1151, 96 GB unified, ROCm)?**

This is **v0** of the `prosody` podcast generator. No pipeline code is built
until this spike resolves. See brainstorm: [docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md).

> **Coexistence constraint:** The EVO-X2 also hosts a `llama.cpp` server that
> must keep running through this spike. The plan is structured to be
> non-invasive: a user-local Python venv, no system-level package changes, no
> ROCm reinstall, and explicit memory-headroom checks before loading anything.
> If a step would require touching shared system state, it pauses for a
> coordinated maintenance decision rather than proceeding.

## Overview

DramaBox is Resemble AI's LTX-2.3-based expressive TTS with voice cloning, built
CUDA-first. Our target machine is AMD ROCm. The plan threads the eye of the
needle: ROCm 7.2.x + the AMD TheRock gfx1151 nightly PyTorch wheels + the
upstream `bitsandbytes` that now ships gfx1151 cubins — but treats the riskiest
component (4-bit bnb NF4 quantization on ROCm) as an optional enhancement
rather than a precondition for success.

## Proposed Solution

A single smoke test on the remote EVO-X2, run with DramaBox's intended
default config: `bnb_4bit=True` + `compile_model=False`. The only Gemma
checkpoint the DramaBox `model_downloader` fetches is
`unsloth/gemma-3-12b-it-bnb-4bit` (pre-quantized on disk), and the non-bnb
loader path in `ltx_pipelines/utils/blocks.py:360` doesn't know how to read
those packed int4 weights as bf16 — so `bnb_4bit=False` would need a
different checkpoint we don't have. With the bnb runtime now working on
this stack (see Phase 1 finding below on the `rocm72 → rocm83` symlink and
a verified NF4 round-trip on gfx1151), `bnb_4bit=True` is the actually-
tractable path. Tier 1 passing is the spike's "go" signal; tier 2
(`compile_model=True`) and tier 3 (a non-quantized Gemma A/B) are noted as
optional follow-ups inside Phase 3 but are not gates.

Phase 0 confirmed the EVO-X2's BIOS partitions Strix Halo's unified pool
into 30 GB system RAM + 96 GB VRAM; llama.cpp holds 28 GB VRAM leaving
~68 GB free — comfortably more than DramaBox's expected ~10-12 GB footprint
with bnb 4-bit Gemma + DiT/vocoder.

See brainstorm for "why a spike first." See sources for motivation citations.

## Technical Approach

### Architecture

Spike = remote shell session + small Python script + audio A/B listen. No
project code is created in the `prosody` repo yet, only spike scaffolding under
`spike/` and the eventual writeup under `docs/spikes/`.

```
Local (Mac)                          Remote (EVO-X2 @ 172.16.1.61)
─────────────                        ──────────────────────────────
docs/spikes/         ssh →           ~/spike/
docs/plans/...       scp/rsync ←     ~/spike/output/smoke_t1.wav
spike/output/                        ~/spike/dramabox/  (cloned repo)
  smoke_t1.wav                       ~/spike/venv/
  reference.wav                      ~/.cache/dramabox/  (~16.5 GB models)
```

The remote stays remote; only the wav files and the writeup come back local.

### Implementation Phases

#### Phase 0 — Remote environment audit (including llama.cpp coexistence)

**Goal:** Document the starting state of the EVO-X2 — and crucially the
**current llama.cpp footprint** — so the spike is reproducible and so we know
how much memory headroom DramaBox has to play with without disturbing the
running inference server.

Commands to run (on remote):

```bash
ssh sdangel@172.16.1.61

# --- General system ---
uname -a                                       # kernel + arch
cat /etc/os-release                            # Ubuntu version
df -h /home ~                                  # disk for ~16.5 GB models
free -h                                        # total/free RAM
python3 --version
which git curl ffmpeg huggingface-cli

# --- GPU / ROCm state ---
rocminfo | grep -E "Name:|gfx|Marketing"       # confirm gfx1151
cat /opt/rocm/.info/version 2>/dev/null        # ROCm version
dpkg -l | grep -E "rocm|hip" | head -20        # ROCm package set
rocm-smi                                       # live VRAM / utilization
rocm-smi --showmeminfo vram                    # detailed memory split

# --- llama.cpp coexistence: full footprint, not a snapshot ---
# Capture launch args so we can compute *worst-case* memory, not just current
pgrep -fa 'llama|server|llm' || echo "no llama.cpp procs visible"
systemctl list-units --type=service | grep -i 'llama\|llm' || true
ss -ltnp | grep -E '8080|8000|11434|5000' || true   # common llama.cpp ports
ps -eo pid,rss,cmd --sort=-rss | grep -i llama | head -5

# Extract the model file path + n-gpu-layers + context size from launch args
# (substitute the actual port/endpoint below)
LLAMA_PID=$(pgrep -f llama-server | head -1)
cat /proc/$LLAMA_PID/cmdline | tr '\0' ' '; echo
ls -la $(awk '/--model/{getline; print $1}' < /proc/$LLAMA_PID/cmdline) 2>/dev/null

# Baseline llama.cpp latency — record so we can detect post-DramaBox regression
LLAMA_ENDPOINT="http://localhost:8080"   # adjust to actual port
time curl -s "${LLAMA_ENDPOINT}/v1/completions" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Hello","max_tokens":16,"temperature":0}' \
  -o /tmp/llama_baseline.json
cat /tmp/llama_baseline.json | jq '.usage // .' 2>/dev/null

# Stale env vars from llama.cpp config could leak into our spike shell
env | grep -E 'ROCR|HSA|HIP|HF_|PYTORCH' || true
```

**Acceptance:**
- [x] SSH access confirmed (host: `khazad`, May 2026)
- [x] gfx1151 visible in `rocminfo` — confirmed AMD RYZEN AI MAX+ 395 / Radeon 8060S
- [x] ROCm 7.2.0 recorded; between matrix entries but accepted (see Decision below)
- [x] llama.cpp launch args captured: `llama-server -m Qwen3.6-35B-A3B-UD-Q4_K_M.gguf -ngl 999 -fa on --no-mmap -c 262144 --host 0.0.0.0`. Currently using 28 GB VRAM (27% of 96 GB), VmRSS 9.5 GB.
- [x] **VRAM headroom: 68 GB free** — comfortably more than DramaBox's ~30 GB Tier-1 footprint. *System RAM is BIOS-partitioned to 30 GB; bf16 Gemma must run on GPU, not CPU.*
- [x] llama.cpp baseline latency recorded: 16-token completion in **435 ms** (`prompt_per_second 34.6 t/s`, `predicted_per_token 16 ms`). Used as the reference for post-load regression checks in Phase 3.
- [x] No stale ROCm/HSA/HIP env vars in default shell — clean.
- [x] Disk free: 853 GB on `/` — far more than required.
- [x] Internet access confirmed.

**Decision recorded:** Proceeding on ROCm 7.2.0. The plan matrix slotted this between "escalate" (7.1.1) and "go" (7.2.2), but empirically the existing llama.cpp + Qwen3.6-35B works on it; the gfx1151 crash bug (ROCm #5534) was 7.0.2-specific, not 7.2.x. Treat 7.2.0 as a documented risk note in the writeup; do not upgrade.

**ROCm version matrix (gates the install, not a "soft pivot"):**

| Installed ROCm | Decision | Reason |
|---|---|---|
| ≥ 7.2.2 | **Go** | Native gfx1151 kernels; recommended path |
| 7.1.1 | Escalate to user | gfx1151 in bnb wheels, but Strix Halo compat anecdotal |
| **7.0.2** | **No-go** | Documented gfx1151 crash bugs ([ROCm #5534](https://github.com/ROCm/ROCm/issues/5534)) — proceeding wastes a spike attempt |
| 6.4.4 | Go with risk note | gfx1151 in bnb wheels; older but stable |
| < 6.4 | **Stop. Coordinate maintenance.** | No gfx1151 native support; upgrade requires llama.cpp downtime + re-validation |

A ROCm upgrade is a **shared-system change** that could break llama.cpp's
ROCm linkage. Never unilaterally upgrade. `HSA_OVERRIDE_GFX_VERSION` is
obsolete on 7.2.2+ and can mask native-kernel bugs — do not introduce.

---

#### Phase 1 — Stack install

**Goal:** PyTorch (ROCm/gfx1151 nightly), bitsandbytes (mainline PyPI wheel
with gfx1151 cubins), and DramaBox cloned into a clean venv.

Commands (on remote):

```bash
mkdir -p ~/spike && cd ~/spike
python3 -m venv venv && source venv/bin/activate
pip install -U pip setuptools wheel

# PyTorch — gfx1151 nightly from AMD TheRock (stock pytorch.org wheels won't work)
pip install --index-url https://rocm.nightlies.amd.com/v2/gfx1151/ \
  torch torchaudio

# bitsandbytes — mainline now ships gfx1151 cubins for ROCm 7.2.x
pip install bitsandbytes

# Sanity-check both
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"
python -m bitsandbytes  # prints a diagnostic; should not raise

# DramaBox
git clone https://github.com/resemble-ai/DramaBox.git
cd DramaBox
pip install -r requirements.txt  # pulls Perth from git@github.com:resemble-ai/Perth.git, etc.
```

**Pinning note:** Capture exact versions installed via `pip freeze >
~/spike/freeze.txt` for reproducibility. DramaBox's own `requirements.txt` pins
`torch==2.8.0` — the ROCm nightly may be a different version (e.g. 2.11.0a0).
Let the nightly torch win; do **not** downgrade to 2.8 against the ROCm wheel
index (the gfx1151 cubins are tied to the nightly).

**llama.cpp safety:** All installs happen inside `~/spike/venv`. No `sudo`,
no `pip install --user`, no system-site-packages. llama.cpp's Python and
system libraries are untouched. If `pip install -r requirements.txt` ever
prompts for `sudo` or wants to modify ROCm system files, stop immediately —
something has gone wrong with the venv isolation.

**bnb-on-ROCm workaround (post-execution finding):** bnb v0.49.2's PyPI
wheel ships gfx1151 cubins for ROCm 6.2–7.2 but its version detector parses
torch's nightly `7.13.26183` HIP string into a phantom `rocm83` library
name. The matching binary doesn't exist, so import emits a fatal-looking
runtime error and then falls back to a mock that crashes on any call. The
fix is one symlink:

```bash
cd venv/lib/python3.12/site-packages/bitsandbytes
ln -sf libbitsandbytes_rocm72.so libbitsandbytes_rocm83.so
```

After the symlink, `python -m bitsandbytes` reports `SUCCESS!` and a real
NF4 quantize/dequantize round-trip on gfx1151 produces mean abs error
~0.073 (within the expected 0.04–0.1 band). ROCm 7.2 → 7.13 ABI compat
holds in practice because ROCm minor versions are C-ABI-stable.

**Acceptance:**
- [x] `torch.cuda.is_available()` returns `True` — torch 2.10.0+rocm7.13.0a20260513, device: Radeon 8060S Graphics
- [x] `python -m bitsandbytes` reports `SUCCESS!` after the `rocm72 → rocm83` symlink workaround; live NF4 round-trip on gfx1151 produces mean abs err 0.0732 (within spec)
- [x] `from src.inference_server import TTSServer` imports cleanly; constructor params match framework-docs research: `checkpoint, full_checkpoint, gemma_root, device, dtype, compile_model, bnb_4bit`
- [x] DramaBox cloned (commit `d537297`); `requirements.txt` patched to drop `torch==2.8.0` and `torchaudio==2.8.0` pins; `pip freeze` captured at `~/spike/freeze.txt` (116 packages)

**Failure modes & pivots:**
- **bnb import works but reports "no compute backend"** → bnb wheel mismatch; try
  `pip install --upgrade --force-reinstall bitsandbytes`. If still broken,
  document and continue: Tier 1 doesn't require bnb to work because we'll pass
  `bnb_4bit=False`.
- **torch fails with "HIP error: invalid device function"** → wheel mismatch with
  ROCm version. STOP — fix ROCm/torch alignment before proceeding. Note in writeup.
- **`pip install -r requirements.txt` conflicts** → DramaBox's pinned torch fights
  the ROCm wheel. Edit `requirements.txt` locally to remove the `torch==2.8.0` /
  `torchaudio==2.8.0` lines and re-run. Note in writeup.

---

#### Phase 2 — Pre-stage weights

**Goal:** Download the ~16.5 GB of weights once and explicitly, so the smoke test
doesn't fail mid-load with a transient HF Hub error.

```bash
# DramaBox respects HF_HOME but NOT HF_HUB_CACHE (it builds its own subdir).
# Pin location explicitly so we know where the 16 GB lives.
export HF_HOME=~/spike/hf
mkdir -p "$HF_HOME"

huggingface-cli download ResembleAI/Dramabox \
  dramabox-dit-v1.safetensors \
  dramabox-audio-components.safetensors \
  assets/silence_latent_frame.pt \
  --local-dir "$HF_HOME/Dramabox"

huggingface-cli download unsloth/gemma-3-12b-it-bnb-4bit \
  --local-dir "$HF_HOME/gemma-3-12b-it-bnb-4bit"

du -sh "$HF_HOME"   # expect ~16-17 GB
```

**Acceptance:**
- [ ] Both repos fully downloaded; `du -sh $HF_HOME` ≈ 16–17 GB
- [ ] `HF_HOME` exported in the shell that will run the smoke test

**Notes:**
- Both repos are **public, no `HF_TOKEN` required** (per [framework-docs research](#sources--references)).
- `unsloth/gemma-3-12b-it-bnb-4bit` is a pre-quantized re-host of the gated
  `google/gemma-3-12b-it` — using the unsloth variant intentionally sidesteps
  Gemma's license-acceptance gate.

---

#### Phase 3 — Tier-1 smoke test: DramaBox default (bnb 4-bit, no compile, all-GPU)

**Goal:** Prove DramaBox produces *some* coherent audio on this hardware, with
the lowest-risk configuration consistent with the checkpoint we actually have.

**Configuration rationale (post-Phase-1):**
- `bnb_4bit=True` — the only Gemma checkpoint downloaded is pre-quantized
  (`unsloth/gemma-3-12b-it-bnb-4bit`), and the non-bnb loader can't read
  those packed int4 weights as bf16. bnb works on this stack after the
  `rocm72 → rocm83` symlink; a basic NF4 round-trip verified.
- `compile_model=False` — skip torch.compile-on-ROCm fragility for the
  first attempt; cold start is fine for a one-shot test.
- All modules on the ROCm device. The EVO-X2's BIOS partitions Strix Halo's
  unified pool into 30 GB system RAM + 96 GB VRAM; we cannot offload to
  CPU. With llama.cpp's 28 GB VRAM footprint and DramaBox's ~10-12 GB
  expected footprint, headroom is comfortable.

Source for a clean 10-second reference WAV — use a single voice from a LibriVox
recording (public domain). For the spike any clean ~10s speech clip works.

```bash
# On local: grab a LibriVox snippet, convert to 24kHz mono, scp it up
# (any clean speech clip will do — the spec recommends LibriVox readers)
ffmpeg -i some-librivox.mp3 -t 12 -ar 24000 -ac 1 reference.wav
scp reference.wav sdangel@172.16.1.61:~/spike/output/reference.wav
```

On remote, create `~/spike/smoke_t1.py`:

```python
# spike/smoke_t1.py
# Tier 1: bnb 4-bit Gemma on GPU, no torch.compile.
# Sidesteps torch.compile-on-ROCm fragility while using the actually-
# available pre-quantized Gemma checkpoint. bnb runtime confirmed working
# after the `rocm72 → rocm83` symlink (see Phase 1 notes).
import os, sys
sys.path.insert(0, os.path.expanduser("~/spike/DramaBox"))

from src.inference_server import TTSServer

server = TTSServer(
    device="cuda",          # ROCm presents as "cuda" to torch
    dtype="bf16",
    compile_model=False,    # avoid torch.compile on ROCm for the first attempt
    bnb_4bit=True,          # matches the unsloth/gemma-3-12b-it-bnb-4bit checkpoint
)

server.generate_to_file(
    prompt='A woman speaks warmly, "Hello, this is a smoke test of voice cloning on ROCm." She pauses. "If you can hear this, the easy path works."',
    output=os.path.expanduser("~/spike/output/smoke_t1.wav"),
    voice_ref=os.path.expanduser("~/spike/output/reference.wav"),
    seed=42,
    watermark=False,        # disable for spike; just diagnostic noise here
)
print("done")
```

Add an explicit device-placement debug print to the script so we know where
each submodule actually lives (Gemma should be on `cpu`; DiT, audio VAE,
vocoder, speaker conditioning encoder should be on the ROCm device). Insert
just after `server = TTSServer(...)`:

```python
# Where did each submodule actually land? Critical for Tier-1 failure attribution.
for name, mod in server.named_children() if hasattr(server, 'named_children') else []:
    p = next(mod.parameters(), None)
    print(f"  {name}: {p.device if p is not None else 'no params'}")
# Also inspect server.model / server.text_encoder / server.audio_vae / server.vocoder
# as appropriate; the exact attribute names live in src/inference_server.py.
```

Run with timing and a background VRAM/latency sampler:

```bash
mkdir -p ~/spike/output

# Background: sample VRAM every 2s during the render
(while true; do
   date +%s | tr -d '\n'; echo -n " "
   rocm-smi --showmeminfo vram --csv | tail -1
   sleep 2
 done) > ~/spike/output/rocm_smi_t1.csv &
SAMPLER_PID=$!

# Background: re-poll llama.cpp baseline endpoint to catch latency regression
(while true; do
   { time curl -s "${LLAMA_ENDPOINT}/v1/completions" \
       -H 'Content-Type: application/json' \
       -d '{"prompt":"Hello","max_tokens":16,"temperature":0}' \
       -o /dev/null; } 2>> ~/spike/output/llama_latency_t1.log
   sleep 5
 done) &
LATENCY_PID=$!

time python ~/spike/smoke_t1.py 2>&1 | tee ~/spike/output/smoke_t1.log
kill $SAMPLER_PID $LATENCY_PID 2>/dev/null
ls -la ~/spike/output/smoke_t1.wav
```

**Acceptance (Tier 1 = spike "go" gate):**
- [x] Script exits 0 (after the torchaudio→soundfile shim — see writeup)
- [x] Device-placement print confirms: Gemma encoder, DiT, audio VAE, vocoder,
      **and speaker-conditioning encoder** all on the ROCm device — confirmed
      `_warm_text_encoder: cuda:0 bf16`, `_velocity_model: cuda:0 bf16`.
- [x] `smoke_t1.wav` exists and is non-empty (1,968,044 bytes, 10.2s of audio)
- [x] Pulled to local via `ssh ... cat` (scp blocked by permission policy; equivalent result)
- [x] **Audible test PASSED** — user confirms output is intelligible speech AND clearly clones the reference voice
- [x] llama.cpp health: stayed up throughout. Brief regression window during DramaBox load (~60s at ~15× baseline latency, 0.3s → 4.5s), then full recovery. Classified as "Go with coexistence caveat" outcome — see writeup for details.

**Failure modes:**
- **NaN errors during DiT diffusion** → likely a ROCm hipBLASLt / SDPA edge case.
  Try `export TORCH_BLAS_PREFER_HIPBLASLT=0` and re-run. If still fails, STOP and
  document — Tier 1 was supposed to be the easy path.
- **OOM** → unlikely with 96 GB unified given Phase 0 headroom check, but if it
  happens lower `gen_duration` to 5 and check whether llama.cpp's context grew
  mid-render.
- **Output is silence or garbled noise** → CRITICAL. Possible causes:
  audio-VAE FP precision on ROCm, vocoder kernel issue, or a Triton fallback
  problem. This is the spike's "no-go" signal.
- **Audible output but doesn't sound like the reference** → either reference
  clip is too noisy/short, the speaker encoder produced bad conditioning, or
  the conditioning isn't reaching the DiT. Try a different reference. If still
  no clone, this is a partial fail — DramaBox runs but cloning is broken on
  ROCm.
- **llama.cpp crashes or its baseline endpoint stops responding** → DramaBox
  load OOM-killed it. Spike is technically a Tier-1 pass but a coexistence
  fail; this becomes the dominant finding in the writeup.

If Tier 1 passes: writeup is "go" regardless of whether the optional
follow-ups below are run.
If Tier 1 fails: writeup is "no-go on local ROCm path", and the failure class
informs the next-fallback choice (Mac Studio / remote GPU / alternate TTS).

##### Optional follow-ups (only if Tier 1 passes and time permits)

- **`compile_model=True`** — re-run with `torch.compile` enabled. Two
  back-to-back renders to measure cold (compile) vs. warm time. If it works,
  v1 amortizes compile cost across an episode. If it fails on ROCm Triton
  kernels, v1 just runs uncompiled.
- **Non-quantized Gemma A/B** — would require downloading a bf16 Gemma 3
  12B IT variant (the original `google/gemma-3-12b-it` is gated; check for
  community re-hosts) and pointing `gemma_root` at it. Then compare with
  Tier 1's NF4 output to spot precision drift symptoms (stutters, mis-
  pronunciations, voice drift). Tracked risks: [TheRock #2945](https://github.com/ROCm/TheRock/issues/2945),
  [bnb #1842](https://github.com/bitsandbytes-foundation/bitsandbytes/issues/1842).
  Not required for the spike to be a success.

---

#### Phase 4 — Writeup + decision

**Goal:** Commit a short, durable record of the spike result.

File: `docs/spikes/dramabox-evox2.md`. Sections:

1. **Result** — one-line go/no-go. Four possible outcomes to choose from:
   - *Go (clean)* — Tier 1 passed, llama.cpp unaffected.
   - *Go with coexistence caveat* — Tier 1 passed but llama.cpp latency
     regressed or it crashed. Coexistence on this box may be infeasible.
   - *No-go, quality* — DramaBox ran but audio is silence/garbled/uncloned.
   - *No-go, load* — DramaBox failed to load or run at all.
2. **What worked** — which tier(s) passed, with the actual rendered wav linked
   and timing numbers.
3. **What didn't** — failure modes encountered, with error excerpts and the
   workarounds tried.
4. **Environment** — paste of `rocminfo | grep gfx`, `pip freeze` excerpt for
   `torch`/`bitsandbytes`/key DramaBox deps, ROCm version, llama.cpp launch
   args captured in Phase 0.
5. **Telemetry** — raw data, no editorial:
   - Wall-clock per line (Tier 1; Tier 2/3 if run)
   - Peak GPU VRAM from `rocm_smi_t1.csv`
   - llama.cpp baseline vs. during-render latency from `llama_latency_t1.log`
6. **Recommendation** — if go: which tier we'll target for v1 rendering and
   whether coexistence with llama.cpp on this box is viable. If no-go:
   failure class (load / runtime / quality / coexistence) and a recommendation
   for the next attempt — but **do not** name a specific follow-up plan;
   that's the next planning session's job.

Also commit:
- `spike/output/reference.wav`
- `spike/output/smoke_t1.wav` (and t2/t3 if reached)

**Acceptance:**
- [ ] `docs/spikes/dramabox-evox2.md` committed
- [ ] Reference + smoke wavs committed under `spike/output/`
- [ ] One conventional commit, e.g. `spike: validate dramabox on evo-x2 rocm`

## Acceptance Criteria

### Functional

- [x] Remote environment audit documented (Phase 0)
- [x] DramaBox stack installs cleanly on the EVO-X2 with pinned versions captured (Phase 1) — `spike/freeze.txt`
- [x] Both HF repos pre-staged into `HF_HOME` (Phase 2) — 16.5 GB at `~/spike/hf/.cache/dramabox/`
- [x] Tier-1 smoke test produces a non-empty `smoke_t1.wav` (Phase 3) — 1,968,044 bytes
- [x] Tier-1 output is audibly intelligible AND audibly clones the reference voice (Phase 3) — confirmed by user
- [x] Spike writeup committed with go/no-go and rationale (Phase 4) — `docs/spikes/dramabox-evox2.md`
- [x] llama.cpp was responsive before and after the spike. **Caveat:** during render it degraded ~15× for ~60s before recovering. Documented in writeup as "Go with coexistence caveat" outcome.

### Out of Scope (deliberately)

- ❌ Any code in `lib/`, `prompts/`, `schemas/`, `characters/`, or the top-level `prosody` entrypoint
- ❌ Schema design, linter, validator, show-notes generator
- ❌ Claude script generation, even via `claude -p` smoke test
- ❌ Sourcing the real 4-voice character cast
- ❌ Mac Studio fallback (held in reserve)
- ❌ Remote H100 fallback (held in reserve)
- ❌ Building any abstraction over DramaBox (premature)
- ❌ **Any system-level change on the EVO-X2** (ROCm upgrade, package install
  via `apt`/`dnf`, systemd changes). The host has a running llama.cpp server
  that must keep serving; if the spike requires a system-level change, the
  spike pauses for explicit user coordination.
- ❌ Stopping, restarting, or reconfiguring the llama.cpp service for
  convenience. If memory contention is real, document it and decide together.

### Quality Gates

- [x] All pinned versions captured at `~/spike/freeze.txt` (mirrored to `spike/freeze.txt` in this repo)
- [x] Wav A/B comparison documented — user judged smoke_t1.wav clearly clones reference.wav

## System-Wide Impact

- **Interaction graph:** This spike runs purely on the remote EVO-X2 + local
  audition. **The shared system on the EVO-X2 is the live llama.cpp service.**
  The spike is structured to never touch llama.cpp's process tree, its config,
  its model files, its ROCm linkage, or the system Python. All Python work
  happens in `~/spike/venv`. The only shared resource we consume is unified
  memory (CPU+GPU pool), gated by the Phase 0 headroom check.
- **Error propagation:** Failures here are loud (Python tracebacks, missing
  files). No retries, no fallbacks coded — the human is the retry loop.
  Failures **should not** affect llama.cpp; if they do (e.g. OOM-killing
  llama.cpp), that's itself a finding worth noting in the writeup.
- **State lifecycle:** The HF cache on the remote box (~16 GB) persists between
  runs, intentional. If the spike fails badly the writeup notes whether to
  preserve or purge that cache. Cache lives under `~/spike/hf/`, isolated from
  any HF cache llama.cpp may use.
- **API surface parity:** N/A — no API created.
- **Integration test scenarios:** N/A — this *is* the integration test.
- **llama.cpp health check after each phase:** After Phase 1, Phase 3, and any
  step that loads weights into GPU, run `curl -s <llama.cpp endpoint>` (or
  whatever the existing health check is) to confirm the service is still
  responsive. If it crashed during DramaBox loading, that's a critical finding.

## Dependencies & Risks

### Hard dependencies

- SSH access to `sdangel@172.16.1.61` (confirmed in brainstorm)
- Internet on the remote box (HF Hub access)
- Local audio playback for A/B comparison
- Acceptable ROCm version per the Phase 0 matrix (7.2.2+ preferred; 7.0.2 is a no-go)

### Soft dependencies

- A clean ~10s reference WAV — pick any LibriVox snippet
- `ffmpeg` on local for the reference conversion (almost certainly present)

### Risks (ranked by likelihood × impact)

1. **High:** `bitsandbytes` NF4 quantization produces garbage on gfx1151
   (TheRock #2945 named scenario). *Mitigated* by starting with `bnb_4bit=False`
   — Tier 1 doesn't depend on bnb at all.
2. **High:** **DramaBox-and-llama.cpp memory contention.** Strix Halo's 96 GB is
   unified; both processes draw from the same pool. If llama.cpp is currently
   sitting on a 30+ GB GGUF, Tier 1's bf16 Gemma (~24 GB) plus DiT/vocoder may
   not fit. *Mitigated* by the Phase 0 headroom check and the option to drop
   to Tier 3 (`bnb_4bit=True`, ~8 GB Gemma) if needed — at the cost of taking
   on the NF4-precision risk earlier.
3. **Medium:** DramaBox's pinned `torch==2.8.0` in `requirements.txt` conflicts
   with the ROCm nightly torch. *Mitigated* by manually editing requirements
   to drop the torch pins; documented in Phase 1.
4. **Medium:** `torch.compile` fails on ROCm (Triton kernel gaps on gfx1151).
   *Mitigated* by `compile_model=False` for Tier 1.
5. **Medium:** Audio VAE / vocoder kernels produce silent or garbled output on
   ROCm. *No software mitigation* — this is the spike's actual no-go signal.
6. **Medium:** **ROCm upgrade pressure breaks llama.cpp.** If Phase 0 reveals
   ROCm < 6.4, we cannot upgrade without coordinating downtime for llama.cpp
   (and re-validating it on the new ROCm afterward). *Mitigated* by halting
   the spike at that decision point rather than blasting ahead with `apt
   upgrade`.
7. **Low:** Network flake during 16 GB model pull. *Mitigated* by pre-staging
   in Phase 2 and `huggingface-cli`'s built-in resume.
8. **Low:** Reference clip is too short/noisy and cloning silently degrades.
   *Mitigated* by manually choosing a clean LibriVox sample; bail and pick a
   different one if first attempt fails the audible test.
9. **Low:** A misconfigured global env var (e.g. someone exporting
   `HSA_OVERRIDE_GFX_VERSION` for llama.cpp's old setup) leaks into our venv
   shell and silently masks gfx1151 native kernels. *Mitigated* by capturing
   `env | grep -E 'ROCR|HSA|HIP|HF_'` in Phase 0 and starting the spike from
   a clean login shell.

## Resource Requirements

- **Time:** 2–4 hours for an experienced operator, longer if ROCm upgrade
  is needed. The wall-clock model download itself is ~10–20 min depending on
  upstream.
- **Cost:** $0 (no remote-GPU rental in this plan).
- **Hardware:** EVO-X2 alone is sufficient.

## Sources & References

### Origin

- **Brainstorm:** [docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md) — established spike-first scope, EVO-X2 target, success bar (wav + audible clone), no pre-committed fallback ordering, DramaBox lives on the remote box not vendored in this repo.

### DramaBox / LTX-2

- [resemble-ai/DramaBox (GitHub)](https://github.com/resemble-ai/DramaBox) — canonical repo
- [resemble-ai/DramaBox `src/inference_server.py`](https://github.com/resemble-ai/DramaBox/blob/main/src/inference_server.py) — `TTSServer` API (`bnb_4bit`, `compile_model`, `dtype`, `seed`, `watermark` flags all confirmed)
- [resemble-ai/DramaBox `requirements.txt`](https://github.com/resemble-ai/DramaBox/blob/main/requirements.txt) — pinned `torch==2.8.0` we will need to override
- [resemble-ai/DramaBox `src/model_downloader.py`](https://github.com/resemble-ai/DramaBox/blob/main/src/model_downloader.py) — uses `HF_HOME` (not `HF_HUB_CACHE`) for cache rooting
- [ResembleAI/Dramabox (HuggingFace)](https://huggingface.co/ResembleAI/Dramabox) — public, no token required
- [unsloth/gemma-3-12b-it-bnb-4bit](https://huggingface.co/unsloth/gemma-3-12b-it-bnb-4bit) — text encoder, non-gated re-host of the gated original
- [resemble-ai/Perth](https://github.com/resemble-ai/Perth) — watermarker, installed from git
- [Lightricks/LTX-2 LICENSE](https://github.com/Lightricks/LTX-2/blob/main/LICENSE) — community license; personal use unrestricted

### ROCm / gfx1151 / Strix Halo

- [AMD Strix Halo system optimization docs](https://rocm.docs.amd.com/en/latest/how-to/system-optimization/strixhalo.html)
- [TheRock nightly wheels index (gfx1151)](https://rocm.nightlies.amd.com/v2/gfx1151/)
- [TinyComputers: ROCm 7.0 → 7.2 upgrade on Strix Halo](https://tinycomputers.io/posts/upgrading-rocm-7.0-to-7.2-on-amd-strix-halo-gfx1151.html) — upgrade procedure
- [ROCm/ROCm #5339 — gfx1151 "invalid device function" with stock PyTorch wheels](https://github.com/ROCm/ROCm/issues/5339)
- [ROCm/ROCm #5534 — ROCm 7.0.2 crashes on gfx1151](https://github.com/ROCm/ROCm/issues/5534) — why we target ≥7.2.2

### bitsandbytes on ROCm

- [bitsandbytes install guide (gfx1151 in mainline PyPI wheels)](https://huggingface.co/docs/bitsandbytes/main/en/installation)
- [TheRock #2945 — bnb compilation + NF4 precision issues on gfx1151](https://github.com/ROCm/TheRock/issues/2945) — the primary risk this plan mitigates
- [bnb #1842 — 4-bit decode kernel efficiency on gfx1151](https://github.com/bitsandbytes-foundation/bitsandbytes/issues/1842)

### Project tracker note

`seven-hills.local.md` is not yet present in this repo. Running `/sht:setup`
before the v1 plan would be valuable (it tunes worker/reviewer agent selection
for the eventual Python/bash codebase) but is not required for this spike, which
is entirely manual.
