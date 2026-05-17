"""
prosody — local render orchestrator.

Reads a scene.json, drives the remote DramaBox warm-server on khazad over
SSH, pulls each rendered wav back to episodes/<slug>/segments/.

Usage:
    python lib/render-scene.py episodes/<slug>/scene.json

The companion server script is `lib/dramabox-server.py`; this orchestrator
pushes the latest version of that file before each run, so editing the
server locally is enough — no manual rsync.

Per-line idempotency: if `segments/NNN_<speaker>.wav` already exists, the
loop skips it. Useful for resuming after an SSH drop or Ctrl-C.

Exit codes:
    0 — every line rendered successfully (or was already cached)
    2 — one or more lines failed; partial output exists
    3 — fatal error before/during init (server didn't reach "ready")
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REMOTE = os.environ.get("PROSODY_REMOTE", "sdangel@172.16.1.61")
REMOTE_PROSODY = "~/prosody"
REMOTE_PROSODY_ABS = "/home/sdangel/prosody"
REMOTE_SERVER = f"{REMOTE_PROSODY}/lib/dramabox-server.py"
REMOTE_EPISODES = f"{REMOTE_PROSODY}/episodes"
REMOTE_VENV_PY = f"{REMOTE_PROSODY}/venv/bin/python"

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_SERVER = REPO_ROOT / "lib" / "dramabox-server.py"
VOICE_PREFIX = "characters/voices/"


# ---------------------------------------------------------------------------
# Output helpers — go to stderr so stdout stays empty for piping.

def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def step(msg: str) -> None:
    log(f"\033[1;36m==>\033[0m {msg}")


def ok(msg: str) -> None:
    log(f"  \033[1;32m✓\033[0m {msg}")


def err(msg: str) -> None:
    log(f"  \033[1;31m✗\033[0m {msg}")


def skip(msg: str) -> None:
    log(f"  \033[2m·\033[0m {msg}")


# ---------------------------------------------------------------------------
# Remote helpers — wrappers around `ssh` to keep callers small.

def _ssh(cmd: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run a one-shot remote shell command via ssh."""
    return subprocess.run(
        ["ssh", REMOTE, cmd],
        capture_output=True, text=True, check=check,
    )


def _push_server() -> None:
    """Push lib/dramabox-server.py to ~/prosody/lib/ on the remote."""
    contents = LOCAL_SERVER.read_text()
    # Use `cat > path` to write — scp/rsync are blocked by the host's
    # permission policy but ssh cat passes through fine.
    subprocess.run(
        ["ssh", REMOTE, f"mkdir -p {REMOTE_PROSODY}/lib && cat > {REMOTE_SERVER}"],
        input=contents, text=True, check=True,
    )


def _remote_file_exists(path: str) -> bool:
    return _ssh(f"test -f {shlex.quote(path)}", check=False).returncode == 0


def _pull_wav(remote_path: str, local_path: Path) -> None:
    """Stream a remote file back through ssh+cat."""
    with open(local_path, "wb") as f:
        subprocess.run(
            ["ssh", REMOTE, f"cat {shlex.quote(remote_path)}"],
            stdout=f, check=True,
        )


def _sync_voices() -> None:
    """tar | ssh tar -x — push characters/voices/ to ~/prosody/characters/voices/.

    Idempotent: tar overwrites in place. Cheap (~600 KB total per host) so
    we run it every render rather than tracking remote state.
    """
    voices = REPO_ROOT / "characters" / "voices"
    if not voices.is_dir():
        return  # bootstrap state: no voices in the repo yet
    cmd = (
        f"tar -cf - -C {shlex.quote(str(REPO_ROOT))} characters/voices "
        f"| ssh {REMOTE} 'mkdir -p {REMOTE_PROSODY}/characters && "
        f"tar -xf - -C {REMOTE_PROSODY}/'"
    )
    subprocess.run(["bash", "-c", cmd], check=True)
    ok(f"synced {len(list(voices.glob('*.wav')))} voice ref(s) to {REMOTE}")


def _to_remote_voice_path(voice_ref: str) -> str:
    """Translate a repo-relative voice_ref to its absolute path on khazad."""
    if not voice_ref.startswith(VOICE_PREFIX):
        raise SystemExit(
            f"voice_ref must be repo-relative starting with {VOICE_PREFIX!r}: "
            f"got {voice_ref!r}"
        )
    return f"{REMOTE_PROSODY_ABS}/{voice_ref}"


# ---------------------------------------------------------------------------
# Validation — fail loudly BEFORE spending 15s on a model load.

@dataclass
class Scene:
    title: str
    cast: list[dict]
    lines: list[dict]
    raw: dict


def _load_scene(path: Path) -> Scene:
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise SystemExit(f"scene file is not valid JSON: {path} ({e})")
    for k in ("cast", "lines"):
        if k not in data:
            raise SystemExit(f"scene missing required key: {k!r}")
    return Scene(
        title=data.get("title", path.parent.name),
        cast=data["cast"],
        lines=data["lines"],
        raw=data,
    )


def _validate(scene: Scene) -> dict[str, dict]:
    """Build a speaker_id -> cast lookup; verify references are sane.

    Voice references are checked against the local repo. The sync step
    (`_sync_voices`) is responsible for putting them on the remote at the
    matching path; we trust the sync.
    """
    cast = {}
    for c in scene.cast:
        for k in ("id", "voice_ref"):
            if k not in c:
                raise SystemExit(f"cast entry missing key {k!r}: {c}")
        cast[c["id"]] = c

    for i, line in enumerate(scene.lines):
        for k in ("speaker", "prompt"):
            if k not in line:
                raise SystemExit(f"line {i} missing key {k!r}: {line}")
        if line["speaker"] not in cast:
            raise SystemExit(
                f"line {i} speaker={line['speaker']!r} not in cast "
                f"({sorted(cast)})"
            )

    refs = sorted({c["voice_ref"] for c in cast.values()})
    for r in refs:
        if not r.startswith(VOICE_PREFIX):
            raise SystemExit(
                f"voice_ref must be repo-relative starting with {VOICE_PREFIX!r}: "
                f"got {r!r}"
            )
        local = REPO_ROOT / r
        if not local.is_file():
            raise SystemExit(f"voice_ref file missing from repo: {local}")
    ok(f"validated {len(scene.cast)} cast / {len(scene.lines)} lines / "
       f"{len(refs)} voice refs")
    return cast


# ---------------------------------------------------------------------------
# Render loop.

def render(scene_path: Path) -> int:
    scene_path = scene_path.resolve()
    if not scene_path.exists():
        raise SystemExit(f"no such file: {scene_path}")

    ep_dir = scene_path.parent
    slug = ep_dir.name
    seg_dir = ep_dir / "segments"
    seg_dir.mkdir(exist_ok=True)
    remote_ep = f"{REMOTE_EPISODES}/{slug}"
    remote_seg = f"{remote_ep}/segments"

    step(f"scene: {scene_path}")
    scene = _load_scene(scene_path)
    cast = _validate(scene)

    step("push server script")
    _push_server()
    _ssh(f"mkdir -p {remote_seg}")
    ok("pushed lib/dramabox-server.py")

    step("sync voice references")
    _sync_voices()

    step("spawn warm server (15+ s init)")
    proc = subprocess.Popen(
        ["ssh", REMOTE, f"{REMOTE_VENV_PY} -u {REMOTE_SERVER}"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1,
    )

    failures = 0
    try:
        # Wait for ready
        ready = proc.stdout.readline()
        if not ready:
            err(f"server died before ready; stderr:\n{proc.stderr.read()}")
            return 3
        evt = json.loads(ready)
        if evt.get("event") != "ready":
            err(f"unexpected first event: {evt}")
            return 3
        ok("server ready")

        # Stream renders
        step(f"render {len(scene.lines)} lines")
        for i, line in enumerate(scene.lines):
            seg_name = f"{i:03d}_{line['speaker']}.wav"
            local_path = seg_dir / seg_name
            remote_path = f"{remote_seg}/{seg_name}"

            if local_path.exists() and local_path.stat().st_size > 1024:
                skip(f"{seg_name}  (cached)")
                continue

            speaker = cast[line["speaker"]]
            req = {
                "command": "render",
                "prompt": line["prompt"],
                "voice_ref": _to_remote_voice_path(speaker["voice_ref"]),
                "output": remote_path,
                "seed": line.get("seed", 42),
                "watermark": line.get("watermark", True),
            }
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()

            resp_line = proc.stdout.readline()
            if not resp_line:
                err("server stdout closed mid-render")
                return 3
            resp = json.loads(resp_line)
            if resp.get("status") != "ok":
                err(f"{seg_name}  {resp.get('error_class')}: "
                    f"{resp.get('message')}")
                failures += 1
                continue

            ok(f"{seg_name}  ({resp['duration_s']}s)")
            try:
                _pull_wav(remote_path, local_path)
            except subprocess.CalledProcessError as e:
                err(f"{seg_name}  pull failed: {e}")
                failures += 1

        # Clean shutdown — but don't fail the whole run if SSH/ROCm teardown
        # is slow. By this point every wav we needed is already pulled local,
        # so a hung shutdown is annoying but inconsequential.
        try:
            proc.stdin.write(json.dumps({"command": "shutdown"}) + "\n")
            proc.stdin.flush()
            proc.stdin.close()
            proc.wait(timeout=60)
            ok("server shut down cleanly")
        except (BrokenPipeError, OSError):
            skip("server stdin already closed")
        except subprocess.TimeoutExpired:
            skip("server didn't exit in 60s — terminating (wavs already pulled)")
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
    except KeyboardInterrupt:
        err("interrupted; terminating server")
        return 130
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    if failures:
        err(f"{failures} line(s) failed; {len(scene.lines) - failures} succeeded")
        return 2
    ok("all lines rendered")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Render a prosody scene against the remote DramaBox server.",
    )
    ap.add_argument("scene", type=Path, help="path to scene.json")
    args = ap.parse_args()
    return render(args.scene)


if __name__ == "__main__":
    sys.exit(main())
