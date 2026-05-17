"""
prosody — DramaBox warm-server.

Runs on khazad inside the ~/prosody venv. Reads one JSON request per line
from stdin, writes one JSON response per line to stdout. Lives for one
episode; exits cleanly on EOF or `{"command":"shutdown"}`, releasing VRAM.

Wire protocol
-------------
Stdin: one JSON object per line.
  - {"command": "render", "prompt": str, "voice_ref": str, "output": str,
     "seed": int (default 42), "watermark": bool (default true)}
  - {"command": "shutdown"}
  - {"command": "ping"}

Stdout: one JSON object per line. Logs/tqdm go to stderr.
  - {"event": "ready"}                                       — once after init
  - {"status": "ok", "output": str, "duration_s": float}     — after each render
  - {"status": "error", "error_class": str, "message": str,
     "traceback": str}                                       — recoverable
  - {"event": "pong"}                                        — for ping

Design notes
------------
- Workarounds (see docs/spikes/dramabox-evox2.md) apply BEFORE any DramaBox
  import. The bnb symlink is created idempotently here in case the venv was
  reinstalled without bootstrap re-running. The torchaudio.save shim is
  monkey-patched on top of the broken torchcodec path.
- Stdout is redirected to stderr immediately after init so that any DramaBox
  / torch / library print()s don't corrupt the wire protocol. We keep a
  private _STDOUT reference and emit JSON responses through it.
- bnb_4bit=True is required because the only Gemma checkpoint downloaded
  is pre-quantized. compile_model=False because torch.compile-on-ROCm
  gfx1151 is still rough.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

# Stash original stdout BEFORE anything else can grab it. We'll redirect
# sys.stdout to stderr after init so foreign print()s don't corrupt the
# wire protocol; emit() writes through this private handle.
_STDOUT = sys.stdout


def _emit(obj: dict) -> None:
    """Write one JSON object + newline to the original stdout, flush."""
    _STDOUT.write(json.dumps(obj) + "\n")
    _STDOUT.flush()


def _apply_workarounds() -> None:
    """Apply the two spike-derived workarounds.

    1. bnb v0.49.2 picks `libbitsandbytes_rocm83.so` under torch nightly
       7.13's HIP string, but the wheel only ships rocm6x/rocm7{0,1,2}.
       The rocm72 binary ABI-loads fine — symlink it.

    2. torchaudio.save in 2.10 nightly routes through torchcodec, whose
       built libs are ABI-incompatible with torch 2.10.0+rocm7.13
       (undefined symbol: torch_from_blob). Replace with soundfile.write,
       which has zero foreign-library dependencies.
    """
    # 1. bnb symlink — idempotent
    import bitsandbytes  # noqa: F401 — import for path lookup
    bnb_dir = Path(bitsandbytes.__file__).parent
    src = bnb_dir / "libbitsandbytes_rocm72.so"
    dst = bnb_dir / "libbitsandbytes_rocm83.so"
    if src.exists() and not dst.exists():
        dst.symlink_to(src.name)

    # 2. torchaudio.save -> soundfile.write
    import torchaudio
    import soundfile as sf

    def _sf_save(path, wav, sample_rate, *args, **kwargs):
        arr = wav.detach().cpu().numpy() if hasattr(wav, "detach") else wav
        # torchaudio passes [C, T] channels-first; soundfile wants [T] or [T, C].
        if arr.ndim == 2 and arr.shape[0] in (1, 2) and arr.shape[1] > arr.shape[0]:
            arr = arr.T
        sf.write(path, arr, sample_rate)

    torchaudio.save = _sf_save


def _set_paths() -> None:
    """Inject DramaBox modules onto sys.path. Mirrors `lib/dramabox-server.py`'s
    location relative to ~/prosody/DramaBox/."""
    prosody = Path.home() / "prosody"
    dramabox = prosody / "DramaBox"
    for p in (dramabox, dramabox / "src", dramabox / "ltx2"):
        sys.path.insert(0, str(p))
    os.environ.setdefault("HF_HOME", str(prosody / "hf"))


def _handle_render(server, req: dict) -> None:
    """Run one generate_to_file call; emit ok/error response."""
    try:
        output = req["output"]
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        server.generate_to_file(
            prompt=req["prompt"],
            output=output,
            voice_ref=req["voice_ref"],
            seed=req.get("seed", 42),
            watermark=req.get("watermark", True),
        )
        _emit({
            "status": "ok",
            "output": output,
            "duration_s": round(time.time() - t0, 2),
        })
    except Exception as e:  # noqa: BLE001 — recoverable per-line failure
        _emit({
            "status": "error",
            "error_class": type(e).__name__,
            "message": str(e),
            "traceback": traceback.format_exc(),
        })


def main() -> int:
    # Apply workarounds and set paths BEFORE the heavy DramaBox imports.
    _apply_workarounds()
    _set_paths()

    # Import DramaBox — these are slow; everything they print goes to stderr.
    import logging
    logging.basicConfig(level=logging.INFO,
                        stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(message)s")

    from model_downloader import get_all_paths
    from inference_server import TTSServer

    paths = get_all_paths()
    server = TTSServer(
        checkpoint=paths["transformer"],
        full_checkpoint=paths["audio_components"],
        gemma_root=paths["gemma_root"],
        device="cuda",
        dtype="bf16",
        compile_model=False,
        bnb_4bit=True,
    )

    # Init complete. Redirect sys.stdout to stderr so any model-side print()s
    # (Hugging Face, transformers, etc.) can't corrupt our JSON wire protocol.
    sys.stdout = sys.stderr

    _emit({"event": "ready"})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            _emit({"status": "error",
                   "error_class": "JSONDecodeError",
                   "message": str(e)})
            continue

        cmd = req.get("command", "render")
        if cmd == "shutdown":
            break
        if cmd == "ping":
            _emit({"event": "pong"})
            continue
        if cmd == "render":
            _handle_render(server, req)
            continue

        _emit({"status": "error",
               "error_class": "ValueError",
               "message": f"unknown command: {cmd}"})

    return 0


if __name__ == "__main__":
    sys.exit(main())
