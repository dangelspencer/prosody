"""
validate-scene — semantic checks on a scene.json the JSON Schema can't enforce.

Schema (schemas/scene.schema.json) covers shape and primitive constraints.
This script covers cross-references and repo-state checks:

  - every line.speaker is in cast[].id
  - every line.source_ids[] is in sources[].id
  - every cast[].voice_ref points to a file under characters/voices/ in this repo
  - every sources[].url parses with urlparse

Usage:
    python lib/validate-scene.py path/to/scene.json

Exit 0 on success; exit 1 with a clear error per failure (collects multiple
failures before exiting).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
VOICE_PREFIX = "characters/voices/"


def validate(scene_path: Path) -> list[str]:
    errors: list[str] = []
    try:
        scene = json.loads(scene_path.read_text())
    except json.JSONDecodeError as e:
        return [f"scene file is not valid JSON: {e}"]

    cast = scene.get("cast", [])
    sources = scene.get("sources", [])
    lines = scene.get("lines", [])

    cast_ids = {c.get("id") for c in cast if isinstance(c, dict)}
    source_ids = {s.get("id") for s in sources if isinstance(s, dict)}

    for i, line in enumerate(lines):
        speaker = line.get("speaker")
        if speaker not in cast_ids:
            errors.append(
                f"line {i}: speaker {speaker!r} not in cast "
                f"({sorted(x for x in cast_ids if x)})"
            )
        for sid in line.get("source_ids", []) or []:
            if sid not in source_ids:
                errors.append(
                    f"line {i}: source_id {sid!r} not in sources "
                    f"({sorted(x for x in source_ids if x)})"
                )

    for i, c in enumerate(cast):
        if not isinstance(c, dict):
            continue
        ref = c.get("voice_ref", "")
        if not ref.startswith(VOICE_PREFIX):
            errors.append(
                f"cast[{i}] id={c.get('id')!r}: voice_ref {ref!r} must start "
                f"with {VOICE_PREFIX!r}"
            )
            continue
        local = REPO_ROOT / ref
        if not local.is_file():
            errors.append(
                f"cast[{i}] id={c.get('id')!r}: voice_ref file not found at {local}"
            )

    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            continue
        url = s.get("url", "")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append(
                f"sources[{i}] id={s.get('id')!r}: url {url!r} is not a valid http(s) URL"
            )

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", type=Path)
    args = ap.parse_args()

    if not args.scene.exists():
        print(f"validate-scene: no such file: {args.scene}", file=sys.stderr)
        return 1

    errors = validate(args.scene)
    if errors:
        for e in errors:
            print(f"validate-scene: {e}", file=sys.stderr)
        return 1
    print(f"validate-scene: OK  {args.scene}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
