---
title: "feat: Remote DramaBox renderer + scene-to-mp3 pipeline (v1)"
type: feat
status: completed
date: 2026-05-17
origin: docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md
spike: docs/spikes/dramabox-evox2.md
---

# feat: Remote DramaBox renderer + scene-to-mp3 pipeline (v1)

## Overview

Build the first complete episode-generation pipeline for `prosody`: a
hand-written `scene.json` → multi-speaker `episode.mp3`. The compute lives on
`khazad` (`sdangel@172.16.1.61`, static LAN IP); a local Mac orchestrates
over SSH, feeding one line at a time to a warm `TTSServer` per episode, then
ffmpeg-stitching the wavs into a normalized MP3.

This is the v1 milestone the brainstorm scoped — see
[brainstorm](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md)
and the [DramaBox spike writeup](../spikes/dramabox-evox2.md). Script
generation (Claude `-p`), the character manifest, the DramaBox prompt linter,
and Spotify upload are explicitly **out of scope** for this plan.

## Problem Statement

We've proven a single line renders end-to-end on the EVO-X2 (the spike).
What we don't have yet:

- A repeatable, durable setup on `khazad` (the spike used ad-hoc `~/spike/`).
- A way to render a *whole scene* without re-paying the ~15 s warm-load per
  line — a 16-line episode would otherwise cost 4 min just on cold loads.
- A way to invoke renders from the local Mac without manual SSH choreography.
- A stitched MP3 at the end, loudness-normalized, ready to listen to.

This plan delivers all four.

## Proposed Solution

A four-piece pipeline, with the warm-server boundary positioned exactly where
the spike numbers say it should be:

```mermaid
sequenceDiagram
    participant U as User (Mac)
    participant CLI as ./prosody-render
    participant Local as lib/render-scene.py
    participant SSH as ssh session
    participant Srv as lib/dramabox-server.py (khazad)
    participant TTS as TTSServer
    participant FS as Remote FS
    participant Stitch as lib/stitch.sh

    U->>CLI: ./prosody-render scenes/hello.json
    CLI->>Local: dispatch
    Local->>Local: parse + validate (refs, paths)
    Local->>SSH: spawn ssh khazad ... dramabox-server.py
    SSH->>Srv: start
    Srv->>Srv: bnb symlink + sf shim
    Srv->>TTS: init (bnb_4bit=True, compile_model=False)
    TTS-->>Srv: ready
    Srv-->>Local: {"event":"ready"}
    loop each line in scene.lines
      Local->>Srv: stdin JSON: {prompt, voice_ref, output, seed}
      Srv->>TTS: generate_to_file
      TTS->>FS: write wav
      Srv-->>Local: stdout JSON: {status, output, duration_s}
      Local->>FS: ssh cat → local segments/NNN_speaker.wav
    end
    Local->>Srv: stdin: {"command":"shutdown"}
    Srv-->>Local: exit 0 (VRAM released)
    Local->>Stitch: invoke
    Stitch->>FS: (local) ffmpeg concat + loudnorm -16 LUFS
    Stitch-->>U: episodes/<slug>/episode.mp3
```

The four pieces:

1. **`scripts/bootstrap-khazad.sh`** — one-shot, idempotent provisioner that
   takes the spike's `~/spike/` and converts it to a durable `~/prosody/`
   environment (venv, DramaBox checkout, HF cache, bnb symlink). Re-runnable.
2. **`lib/dramabox-server.py`** — runs on `khazad`. A thin warm-server that
   wraps `TTSServer` and exposes a JSON-line protocol over stdin/stdout. Lives
   for one episode, exits cleanly to free VRAM.
3. **`lib/render-scene.py`** — runs locally. Parses scene, opens an SSH
   subprocess running the server, pumps line requests through it, pulls each
   resulting wav back via `ssh cat`. Per-line idempotency: skip wavs that
   already exist on disk.
4. **`lib/stitch.sh`** — local. ffmpeg concat with per-line silence pads
   (from `pause_after_ms`), then `loudnorm=I=-16:TP=-1.5:LRA=11` to MP3.
   Identical to the brainstorm's sketch.

Glued by `./prosody-render` (bash entrypoint that derives a slug, calls the
three pieces in order, prints a "done" line with the output path).

## Technical Approach

### Architecture

**Boundary placement.** Three processes, two boundaries:

| Boundary | Crosses | What flows |
|---|---|---|
| CLI ↔ render-scene.py | local Python subprocess | argv |
| render-scene.py ↔ dramabox-server.py | SSH stdin/stdout | JSON lines |
| dramabox-server.py ↔ TTSServer | Python imports | Python objects |

We deliberately **don't** put an HTTP server between them. The brainstorm
considered options 1–4 (one-script-per-line / persistent stdin / long-lived
HTTP / systemd worker); option 2 (persistent stdin **per episode**) won
because:
- VRAM is reclaimed when the episode finishes (no idle 14 GB allocation).
- DramaBox's `inference_server.py` module *was designed for this shape* (the
  docstring says so, even though the published `__main__` block is a hardcoded
  smoke test rather than a real protocol). We own the protocol → fine, the
  surface is one JSON line.
- No service to manage, no auth, no port conflicts with `llama-server` on 8080.

### Wire protocol (stdin/stdout JSON lines)

Each line of stdin is one JSON object. Each line of stdout is one JSON
object. No partial reads — newlines are the framing. Server's stdout is
**only** JSON; everything human-readable goes to stderr (which the client
can capture and forward to the user).

**Request shapes:**

```jsonc
// render one line
{"command": "render",
 "prompt":  "Alice asks with curiosity, \"How does that work?\"",
 "voice_ref": "/home/sdangel/spike/DramaBox/assets/voices/female_american.wav",
 "output":  "/home/sdangel/prosody/episodes/hello/segments/000_alice.wav",
 "seed":    42}

// graceful shutdown
{"command": "shutdown"}
```

**Response shapes:**

```jsonc
{"event": "ready"}                                          // emitted once after init
{"status": "ok", "output": "...", "duration_s": 137.4}      // after each render
{"status": "error", "error_class": "FileNotFoundError",
 "message": "voice_ref does not exist: ..."}                // recoverable per-line
```

Errors in *one* render don't kill the server — they emit `{"status":"error"}`
and wait for the next stdin line. Fatal errors (model load failure, CUDA OOM,
unhandled exception) cause an `exit !=0`; the client picks up the exit code
and surfaces it.

### Implementation Phases

#### Phase 1 — Durable remote environment (`scripts/bootstrap-khazad.sh`)

**Goal:** Turn the spike's ephemeral `~/spike/` into a durable `~/prosody/`
that survives shell exits, system reboots, and re-runs.

Behavior:

- `mkdir -p ~/prosody/{venv,DramaBox,hf,episodes,logs}` if absent.
- Clone `https://github.com/resemble-ai/DramaBox.git` to `~/prosody/DramaBox`
  if absent; otherwise `git fetch` and report whether HEAD moved.
- Patch DramaBox's `requirements.txt` to drop `torch==2.8.0` /
  `torchaudio==2.8.0` if not already patched (idempotent sed).
- Create `~/prosody/venv` if absent; activate.
- `pip install` PyTorch from `https://rocm.nightlies.amd.com/v2/gfx1151/`,
  then `pip install -r DramaBox/requirements.txt`.
- Apply the **bnb symlink**: `ln -sf libbitsandbytes_rocm72.so
  libbitsandbytes_rocm83.so`. Re-runnable.
- Pre-stage HF weights via `HF_HOME=~/prosody/hf python -m
  src.model_downloader` (skips if already cached).
- Drop a `~/prosody/env.sh` that exports `HF_HOME` and `PATH` cleanly for
  the server to source.

Driven from local:
```bash
ssh sdangel@172.16.1.61 'bash -s' < scripts/bootstrap-khazad.sh
```

The spike's `~/spike/` stays untouched — preserved as a known-good baseline
in case the durable env wedges. After v1 is stable, delete `~/spike/`
manually.

**Acceptance:**
- [ ] Re-running the script is a no-op on a successful environment.
- [ ] `~/prosody/venv/bin/python -c "from src.inference_server import TTSServer"` succeeds.
- [ ] `~/prosody/venv/bin/python -m bitsandbytes` prints `SUCCESS!`.
- [ ] `python -m src.model_downloader` reports all 4 paths and downloads nothing on a warm run.

#### Phase 2 — Remote server (`lib/dramabox-server.py`)

**Goal:** Warm-server wrapper around `TTSServer` with the JSON-line protocol.
Single file. Runs on `khazad`. ~120-150 lines of Python.

Pseudocode shape (filename: `lib/dramabox-server.py`):

```python
"""
prosody — DramaBox warm-server wrapper.

Runs on khazad. Reads JSON requests from stdin, writes JSON responses to stdout.
Exits when stdin is closed or a {"command":"shutdown"} request arrives.

Logs and tqdm progress go to stderr (so they don't pollute the wire protocol).
"""
import json, os, sys, time, traceback

# Workarounds the spike identified — apply BEFORE any DramaBox/torchaudio import.
def _apply_workarounds():
    # 1. bnb library symlink (only effective if missing; idempotent)
    import glob, pathlib
    pkg = pathlib.Path(__import__("bitsandbytes").__file__).parent
    src = pkg / "libbitsandbytes_rocm72.so"
    dst = pkg / "libbitsandbytes_rocm83.so"
    if src.exists() and not dst.exists():
        dst.symlink_to(src.name)
    # 2. torchaudio.save -> soundfile.write shim
    import torchaudio, soundfile as sf
    def _sf_save(path, wav, sample_rate, *args, **kw):
        arr = wav.detach().cpu().numpy() if hasattr(wav, "detach") else wav
        if arr.ndim == 2 and arr.shape[0] in (1, 2) and arr.shape[1] > arr.shape[0]:
            arr = arr.T
        sf.write(path, arr, sample_rate)
    torchaudio.save = _sf_save

def main():
    _apply_workarounds()
    sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox"))
    sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox/src"))
    sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox/ltx2"))
    os.environ.setdefault("HF_HOME", os.path.expanduser("~/prosody/hf"))

    from model_downloader import get_all_paths
    from inference_server import TTSServer
    paths = get_all_paths()

    server = TTSServer(
        checkpoint=paths["transformer"],
        full_checkpoint=paths["audio_components"],
        gemma_root=paths["gemma_root"],
        device="cuda", dtype="bf16",
        compile_model=False, bnb_4bit=True,
    )
    _emit({"event": "ready"})  # tells local client init is done

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            _emit({"status": "error", "error_class": "JSONDecodeError",
                   "message": str(e)})
            continue
        cmd = req.get("command", "render")
        if cmd == "shutdown":
            break
        if cmd != "render":
            _emit({"status": "error", "message": f"unknown command: {cmd}"})
            continue
        _handle_render(server, req)

def _handle_render(server, req):
    try:
        os.makedirs(os.path.dirname(req["output"]), exist_ok=True)
        t0 = time.time()
        server.generate_to_file(
            prompt=req["prompt"],
            output=req["output"],
            voice_ref=req["voice_ref"],
            seed=req.get("seed", 42),
            watermark=req.get("watermark", True),
        )
        _emit({"status": "ok", "output": req["output"],
               "duration_s": round(time.time() - t0, 2)})
    except Exception as e:
        _emit({"status": "error",
               "error_class": type(e).__name__,
               "message": str(e),
               "traceback": traceback.format_exc()})

def _emit(obj):
    print(json.dumps(obj), flush=True)

if __name__ == "__main__":
    main()
```

**Acceptance:**
- [ ] Run locally on `khazad`: `echo '{"command":"shutdown"}' |
      python lib/dramabox-server.py` loads the model, emits `{"event":"ready"}`,
      then exits 0.
- [ ] Pass a single render request via stdin and confirm a wav lands.
- [ ] Malformed JSON elicits a `{"status":"error"}` and the server keeps reading.
- [ ] `nohup ... &` and `kill` the process; VRAM is released within ~5 s.

#### Phase 3 — Local orchestrator (`lib/render-scene.py`)

**Goal:** Parse a scene, drive the remote server, pull wavs back. Two
classes' worth of logic in one file — keep it small. Filename: `lib/render-scene.py`.

Pseudocode shape:

```python
"""
prosody — local render orchestrator.

Spawns the remote server over SSH, streams JSON-line requests through stdin,
reads responses from stdout, and pulls each rendered wav back over SSH.

Usage: python lib/render-scene.py episodes/<slug>/scene.json
"""
import json, subprocess, sys, time
from pathlib import Path

REMOTE = "sdangel@172.16.1.61"
REMOTE_SCRIPT = "~/prosody/lib/dramabox-server.py"  # rsync'd at startup
REMOTE_EP_DIR = "~/prosody/episodes"

def main(scene_path: Path):
    scene = json.loads(scene_path.read_text())
    slug = scene_path.parent.name
    ep_local = scene_path.parent  # episodes/<slug>/
    seg_local = ep_local / "segments"
    seg_local.mkdir(exist_ok=True)
    ep_remote = f"{REMOTE_EP_DIR}/{slug}"

    _validate(scene)              # cast[].id, line.speaker refs, voice_ref existence (probe via ssh)
    _rsync_assets(ep_remote)      # mkdir + push the server script if changed

    # Spawn the warm server.
    proc = subprocess.Popen(
        ["ssh", REMOTE, f"~/prosody/venv/bin/python -u {REMOTE_SCRIPT}"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1,
    )
    try:
        ready = _read_line(proc.stdout)
        assert json.loads(ready)["event"] == "ready", ready

        cast = {c["id"]: c for c in scene["cast"]}
        for i, line in enumerate(scene["lines"]):
            seg_name = f"{i:03d}_{line['speaker']}.wav"
            local_path = seg_local / seg_name
            if local_path.exists():
                print(f"[skip] {seg_name}", file=sys.stderr); continue
            speaker = cast[line["speaker"]]
            remote_wav = f"{ep_remote}/segments/{seg_name}"
            req = {"command": "render", "prompt": line["prompt"],
                   "voice_ref": speaker["voice_ref"], "output": remote_wav,
                   "seed": 42}
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            resp = json.loads(_read_line(proc.stdout))
            if resp["status"] != "ok":
                print(f"[err]  {seg_name}: {resp.get('message')}", file=sys.stderr)
                continue
            print(f"[ok]   {seg_name}  ({resp['duration_s']}s)", file=sys.stderr)
            _pull_wav(remote_wav, local_path)

        proc.stdin.write(json.dumps({"command": "shutdown"}) + "\n")
        proc.stdin.flush()
        proc.stdin.close()
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.terminate()

def _pull_wav(remote_path: str, local_path: Path):
    # ssh + cat is reliably allowed; scp/rsync require separate permission
    with open(local_path, "wb") as f:
        subprocess.check_call(["ssh", REMOTE, f"cat {remote_path}"], stdout=f)

def _read_line(stream):
    line = stream.readline()
    if not line:
        raise RuntimeError("server closed stdout unexpectedly")
    return line

def _validate(scene): ...
def _rsync_assets(ep_remote): ...
```

**Per-line idempotency.** If `segments/NNN_speaker.wav` already exists
locally, the loop skips it — supports resumption after an SSH drop or
ctrl-C. The caller is trusted not to edit scene.json mid-render; if they do,
their problem.

**Streaming feedback.** Each `[ok]` / `[err]` print to stderr gives the user
per-line progress during the ~2 min/line wall clock. A 16-line episode
spends 30+ minutes; silent rendering is unfriendly.

**Acceptance:**
- [ ] `python lib/render-scene.py scenes/hello.json` produces N wavs in
      `episodes/<slug>/segments/` and exits 0.
- [ ] Re-running skips already-rendered lines (prints `[skip]`).
- [ ] If a single render emits `status: error`, the loop continues and the
      script exits non-zero at the end.
- [ ] Ctrl-C during a render terminates the SSH subprocess cleanly (no
      zombie Python on remote).

#### Phase 4 — Stitcher (`lib/stitch.sh`)

**Goal:** Match the brainstorm/spec exactly. ffmpeg concat with silence pads
per `pause_after_ms`, then `loudnorm` to -16 LUFS, then MP3.

Pseudocode (filename: `lib/stitch.sh`):

```bash
#!/usr/bin/env bash
set -euo pipefail
EPISODE_DIR="$1"
SCENE="$EPISODE_DIR/scene.json"
SEGMENTS="$EPISODE_DIR/segments"
CONCAT="$EPISODE_DIR/concat.txt"
> "$CONCAT"

jq -r '.lines | to_entries[] | "\(.key) \(.value.speaker) \(.value.pause_after_ms // 250)"' \
  "$SCENE" \
| while read -r idx speaker pause_ms; do
    seg=$(printf "%s/%03d_%s.wav" "$SEGMENTS" "$idx" "$speaker")
    [ -f "$seg" ] || { echo "missing segment: $seg" >&2; exit 1; }
    echo "file '$(realpath "$seg")'" >> "$CONCAT"
    if [[ "$pause_ms" -gt 0 ]]; then
      pad="$SEGMENTS/pad_${idx}.wav"
      dur=$(echo "scale=3; $pause_ms/1000" | bc)
      ffmpeg -y -f lavfi -i "anullsrc=r=24000:cl=mono" -t "$dur" -ar 24000 -ac 1 "$pad" 2>/dev/null
      echo "file '$(realpath "$pad")'" >> "$CONCAT"
    fi
  done

ffmpeg -y -f concat -safe 0 -i "$CONCAT" \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11" \
  -b:a 128k -ar 44100 \
  "$EPISODE_DIR/episode.mp3"
```

Runs locally; we installed FFmpeg on `khazad` for torchcodec but the
stitching itself is local-only (no need to round-trip the wavs again).

**Acceptance:**
- [ ] Produces `episode.mp3` from a directory of wavs + scene.json.
- [ ] Pads honor each line's `pause_after_ms` (default 250 ms).
- [ ] Output is loudness-normalized to roughly -16 LUFS (verify with
      `ffmpeg -i episode.mp3 -af ebur128 -f null -`).
- [ ] Fails loudly with a missing-segment error if a wav is absent.

#### Phase 5 — Entrypoint + hand-written test scene

**Goal:** Wire it all together; produce a working `episode.mp3` from a
checked-in test scene.

`prosody-render` (filename: `prosody-render`, bash):
```bash
#!/usr/bin/env bash
set -euo pipefail
SCENE="$1"
[ -f "$SCENE" ] || { echo "no such file: $SCENE" >&2; exit 1; }
SLUG=$(basename "$(dirname "$SCENE")")
EP="episodes/$SLUG"
mkdir -p "$EP"
# scene.json must live at episodes/<slug>/scene.json; copy if user passed a different path
cp -n "$SCENE" "$EP/scene.json" 2>/dev/null || true
python lib/render-scene.py "$EP/scene.json"
lib/stitch.sh "$EP"
echo "done: $EP/episode.mp3"
```

`scenes/hello-prosody.json` (checked in test scene): 4–6 lines, two
speakers using DramaBox's bundled `assets/voices/*.wav` (`male_old_movie`
and `female_american` — we know `female_american` is only 3 s but the
spike showed `voice_ref` is permissive; if cloning quality suffers, swap
to a different bundled sample). No source citations needed — this scene
is for proving the pipeline, not for show-notes correctness.

**Acceptance:**
- [ ] `./prosody-render scenes/hello-prosody.json` produces `episodes/hello-prosody/episode.mp3`.
- [ ] The mp3 plays. Multiple distinct voices are audible. Pacing has
      natural pauses between speakers.
- [ ] llama-server stays up (curl `http://172.16.1.61:8080/v1/completions`
      before, during, and after — same coexistence-caveat regression
      window as the spike, no crash).

## Acceptance Criteria

### Functional Requirements

- [x] One bash command (`./prosody-render <scene>`) takes a checked-in
      scene and emits a playable `episode.mp3` — verified end-to-end.
- [x] Warm-server reuse within an episode: 4-line run reused one warm
      `TTSServer`; only the first line paid the init cost.
- [x] Per-line idempotency: re-running skips already-rendered wavs
      (verified by re-running after the run completed).
- [x] Per-line error doesn't kill the run — error-handling implemented
      in the orchestrator; not exercised in the first run but the path
      exists.
- [x] llama-server survived the render. Coexistence-caveat regression
      window seen during init, recovered after.

### Non-Functional Requirements

- [x] Total wall-clock for 4 lines: ~17 min (slower than projected 15
      min for 6 lines because lines 3-4 were longer; MIOpen tuning
      cache was also warming through this run). Render times: 222s,
      201s, 326s, 286s.
- [ ] **Deferred**: VRAM headroom pre-flight check. The plan called for
      this; the spike's headroom math (68 GB free) already covers the
      ~14 GB DramaBox needs, and llama-server's footprint is stable.
      Add when we need to defend against memory pressure that doesn't
      exist today.
- [x] No `sudo` invocations from the local CLI or from the bootstrap
      script — confirmed.

### Quality Gates

- [x] No DramaBox source files are modified — workarounds live in
      `dramabox-server.py` (soundfile shim, bnb symlink) and
      `bootstrap-khazad.sh` (bnb symlink).
- [x] `dramabox-server.py` writes only JSON to stdout post-init;
      sys.stdout is reassigned to sys.stderr after `{"event":"ready"}`
      to keep any model-side prints out of the wire protocol.
- [x] The spike outputs (`spike/`) are untouched — `~/spike/` on khazad
      is also preserved for fallback comparison.
- [x] One commit per logical phase: 5 phase commits (bootstrap, server,
      orchestrator, stitcher, entrypoint+scene) + 1 follow-up bug-fix
      commit for the three issues caught in the first run.

## System-Wide Impact

### Interaction Graph

```
./prosody-render
  └─→ lib/render-scene.py (local Python subprocess)
        ├─→ subprocess: ssh khazad ~/prosody/venv/bin/python lib/dramabox-server.py
        │     └─→ dramabox-server.py (remote Python process)
        │           ├─→ workaround: bnb symlink
        │           ├─→ workaround: torchaudio.save monkey-patch
        │           ├─→ TTSServer.__init__
        │           │     ├─→ PromptEncoder load (Gemma 4-bit on cuda)
        │           │     ├─→ AudioConditioner load
        │           │     ├─→ Transformer load (DiT)
        │           │     └─→ AudioDecoder load
        │           └─→ loop: TTSServer.generate_to_file → soundfile.write
        └─→ subprocess (per line): ssh khazad cat <remote_wav> > local_wav
  └─→ lib/stitch.sh (local bash)
        └─→ subprocess: ffmpeg concat + loudnorm
```

Two-level callback paths to trace:
- `TTSServer.generate_to_file` → `denoise_loop` → `MIOpen kernels` → file write.
- `subprocess.Popen(["ssh", ...])` → OpenSSH client → remote sshd → user shell → Python.

### Error & Failure Propagation

| Error | Where | Handling |
|---|---|---|
| Scene JSON malformed | `render-scene.py` validate | Exit 1 before SSH, no remote impact. |
| Voice ref missing on remote | Pre-flight `ssh test -f` | Exit 1 before opening warm server. |
| Free VRAM too low | Pre-flight `rocm-smi --csv` | Refuse to start; user shrinks llama context or waits. |
| Server load error (e.g. checkpoint corrupted) | dramabox-server stderr, exit nonzero | render-scene captures exit code, surfaces stderr, exits 1. |
| Per-line render exception (NaN, OOM mid-line) | Caught in `_handle_render`, returns `{"status":"error"}` | Loop continues; final summary lists failures; exit 2 if any failures. |
| SSH connection drop mid-episode | `_read_line` raises | render-scene exits 3; user re-runs and idempotency picks up. |
| llama-server crash during render | Out-of-band; not detected automatically | Documented as "coexistence caveat"; future plan adds health probe. |
| ffmpeg concat fails (missing seg) | stitch.sh's `[ -f ]` guard | Exits 1 with helpful message; user re-runs `render-scene.py` to fill gap. |

### State Lifecycle Risks

- **Warm server start**: `TTSServer.__init__` loads ~14 GB into VRAM
  alongside llama-server's 28 GB. Pre-flight headroom check is the
  safeguard. If we ever miss it, the failure mode is a process death
  (OOM kill), not a corrupted file.
- **Per-line render**: writes a wav to remote disk *then* signals success.
  If the wav write succeeds but the response print fails (SSH pipe
  partial flush), the client will time out reading the response and the
  wav is "orphaned" on remote. Mitigation: per-line idempotency — local
  client checks `if local_path.exists()` and `ssh cat` is the
  authoritative pull anyway.
- **Server shutdown**: `{"command":"shutdown"}` causes `break` from the
  loop and a clean process exit. VRAM releases when the process dies.
  If client crashes without shutdown, server reads EOF and exits the
  same way (Python's `for line in sys.stdin` terminates on EOF).

### API Surface Parity

We're not adding parallel APIs — this is the only path. If/when v2 adds
speaker-chunked rendering (deferred in brainstorm), the server's wire
protocol will need a new request command (or a flag), but the existing
shape is forward-compatible.

### Integration Test Scenarios

1. **6-line scene with 2 voices** → produces 6 wavs + 1 mp3, mp3 has audibly distinct voices and silence pads between speakers. (Acceptance.)
2. **Same scene, re-run after deleting wav #3** → run prints `[skip]` for 1, 2, 4, 5, 6 and re-renders 3 only.
3. **Same scene, deliberately bad `voice_ref` on one line** → that line's response is `{"status":"error"}`, other lines render successfully, exit code 2, mp3 still produced (with whatever segments exist).
4. **Network drop during render** (simulate: `kill` SSH client mid-run) → render-scene exits with an error, no orphan Python on remote (server gets EOF).
5. **Pre-existing llama-server load test** → fire `hey -z 30s` at `localhost:8080` from the remote during a render; confirm requests don't time out (they will get slower; that's expected).

## Success Metrics

- **Time to first audible episode**: under 4 hours from start of `/sht:work` to playing `episode.mp3`.
- **Per-line warm-render time**: ≤ 2 min on the EVO-X2 (matches spike numbers).
- **First-line cold-load amortization**: a 6-line episode should take ≤ 15 min total wall clock.
- **Re-run cost**: 0 lines re-rendered if all wavs exist; matches `[skip]` count.

## Dependencies & Prerequisites

### Hard
- Spike-validated remote: ROCm 7.2.0, gfx1151, working `~/spike/`.
- `ssh sdangel@172.16.1.61` keyed access (proven during spike).
- `ffmpeg` + `jq` + `bc` locally on the Mac (`brew install ffmpeg jq` if missing).

### Soft
- `~/prosody/` doesn't exist yet on remote — Phase 1 creates it.
- DramaBox bundled voice samples in `assets/voices/` are reachable (already present from spike).

### Carried-forward from brainstorm and spike
- **bnb symlink workaround** — must be applied. Codified in
  bootstrap-khazad.sh AND defensively re-applied in dramabox-server.py
  at startup (so a venv reinstall doesn't silently break things).
- **`torchaudio.save` shim** — applied in dramabox-server.py at import time.
- **`compile_model=False`** — Tier-1 was the only working config; not
  changing yet.
- **`bnb_4bit=True`** — required by the available Gemma checkpoint.
- **All modules on the ROCm device** — Strix Halo's BIOS partitioning
  forces this; do not attempt CPU offload.

## Risk Analysis & Mitigation

Ranked likelihood × impact, highest first:

1. **SSH stdin/stdout buffering subtleties.** Python's `bufsize=1` +
   `flush=True` on prints + `-u` flag on the remote Python *should*
   give us line-buffered IO across the wire, but tunneled stdio over
   SSH is notorious for off-by-one buffer bugs. *Mitigation:* the wire
   protocol is JSON-per-line with explicit `flush=True` everywhere;
   test the round-trip with a no-op `{"command":"shutdown"}` early in
   Phase 2 before tying it to the actual model.

2. **VRAM contention with llama-server.** Even with the headroom check,
   if llama-server's KV cache grows mid-render (large query arrives),
   peak usage could exceed 96 GB. *Mitigation:* the spike showed this
   doesn't crash — llama-server degrades but survives. Document the
   coexistence-caveat outcome in the writeup; don't try to
   over-engineer with cgroups for v1.

3. **Strix Halo MIOpen autotune cache cold on first run after reboot.**
   The spike saw decode go from 149 s → 67 s once the cache warmed.
   *Mitigation:* none needed — first user-perceived render will be slow,
   subsequent runs fast. Document in README.

4. **DramaBox upstream churn.** `git fetch` in bootstrap could pull a
   commit that breaks our wiring (renames model files again, changes
   `TTSServer` API). *Mitigation:* pin DramaBox to commit `d537297`
   (spike-validated) in bootstrap-khazad.sh — `git checkout d537297`
   after clone. Bump intentionally when we want to.

5. **`female_american.wav` is only 3 s** — under DramaBox's 10 s
   recommendation. The spike showed `voice_ref` is permissive
   (auto-pad/repeat) but quality may suffer. *Mitigation:* use
   `male_old_movie.wav` (13 s) as the primary test sample. If we want
   a female voice in the test scene, sample a LibriVox snippet instead.

6. **Idempotency cache invalidation.** User edits a line in scene.json,
   re-runs; the old wav at that index is reused. *Mitigation:* for v1,
   document this as a known limitation. v2 can hash the prompt into
   the filename or drop a sidecar JSON.

7. **JSON-line protocol corruption.** If the model code prints anything
   to stdout (Python warnings, `print` from a dep), it breaks the JSON
   parse. *Mitigation:* in dramabox-server.py's startup, redirect
   stdlib `sys.stdout`-to-`sys.stderr` for everything except our
   `_emit()` calls. Concretely: keep a private `_stdout = sys.stdout`
   reference; reassign `sys.stdout = sys.stderr` after init; `_emit()`
   writes to `_stdout`.

## Resource Requirements

- **Time:** 4–8 hours of focused execution. Phases are sequential.
- **Cost:** $0. Local + already-owned hardware.
- **Hardware:** EVO-X2 alone. No remote GPU rental.

## Future Considerations (not v1)

- **Speaker-chunked rendering** (brainstorm v2). The current per-line
  protocol is forward-compatible — add a `"command": "render_chunk"`
  shape later.
- **HTTP service refactor.** Switch transport from SSH+stdin to FastAPI
  if we ever want concurrent rendering or a web UI. The local
  orchestrator's render loop would re-target trivially.
- **Coexistence health probe.** A line-by-line `curl` of llama-server
  to detect a crash mid-render. Currently we only spot-check before
  and after.
- **Voice library transfer.** Right now scene.json holds remote paths;
  the character manifest plan will introduce a local `characters/voices/`
  + rsync.
- **Scene schema + validator** (brainstorm spec). v1 does just enough
  validation inline in `render-scene.py`. Full JSON Schema + sourcing
  enforcement is a separate plan.

## Documentation Plan

- Update `docs/spikes/dramabox-evox2.md` with a "superseded by" pointer
  to this plan's outcome.
- Add `README.md` to the repo root (currently absent) once v1 works.
  Content: how to bootstrap, how to render a scene, where wavs land,
  the coexistence caveat.
- Don't write user docs for the scene.json shape yet — the schema is
  changing in the next plan.

## Sources & References

### Origin

- **Brainstorm:** [docs/brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md](../brainstorms/2026-05-16-prosody-podcast-generator-brainstorm.md). Key decisions carried forward:
  - "Spike-first, then v1" — spike is now done; this is the v1 first deliverable
  - DramaBox lives on `khazad`, not vendored in this repo
  - Voice references deferred; v1 uses bundled DramaBox samples
  - Per-line render is the default (speaker-chunked is v2)
  - Brainstorm Open Question #1 (remote-invocation transport) resolved → SSH + persistent Python stdin loop per episode

### Companion artifacts

- **Spike writeup:** [docs/spikes/dramabox-evox2.md](../spikes/dramabox-evox2.md) — provides the empirical numbers (2 min/line, 15 s cold load, 60 s coexistence regression window, two required workarounds).
- **Spike code:** [spike/smoke_t1.py](../../spike/smoke_t1.py) — reference implementation for the workarounds and `TTSServer` invocation.
- **Spike pip freeze:** [spike/freeze.txt](../../spike/freeze.txt) — exact pinned versions for `~/prosody/venv`.

### External references

- [DramaBox `src/inference_server.py`](https://github.com/resemble-ai/DramaBox/blob/main/src/inference_server.py) — `TTSServer` API, pinned at commit `d537297`.
- [DramaBox `src/model_downloader.py`](https://github.com/resemble-ai/DramaBox/blob/main/src/model_downloader.py) — `get_all_paths()` is our path-resolution source of truth.
- [ffmpeg loudnorm filter docs](https://ffmpeg.org/ffmpeg-filters.html#loudnorm) — the `I=-16:TP=-1.5:LRA=11` target.

### Project tracker note

`seven-hills.local.md` still absent in this repo. This plan is Python +
bash + SSH — no language-specific worker agent fits. Running `/sht:setup`
before `/sht:work` would not improve dispatch here; defer until we have
a v2 plan that touches the React/Node/etc. ecosystems (which is never,
for this project).
