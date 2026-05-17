"""
cast-from-topic — pick the cast for an episode.

v2 is trivial: return every host with active: true. The topic argument is
reserved for v3+ when guests land and topic-keyword scoring becomes
meaningful.

Usage:
    python lib/cast-from-topic.py "<topic string>"
    python lib/cast-from-topic.py "<topic>" --explicit host_alice,host_ben
    python lib/cast-from-topic.py "<topic>" --manifest path/to/manifest.json

Output: a JSON object {"cast": [...]} on stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("topic", help="topic string (unused in v2; reserved for guest scoring)")
    ap.add_argument(
        "--manifest",
        type=Path,
        default=REPO / "characters" / "manifest.json",
    )
    ap.add_argument("--explicit", help="comma-separated cast IDs to force-include")
    args = ap.parse_args()

    if not args.manifest.exists():
        print(f"cast-from-topic: manifest not found: {args.manifest}", file=sys.stderr)
        return 1

    manifest = json.loads(args.manifest.read_text())
    chars = {c["id"]: c for c in manifest.get("characters", [])}

    if args.explicit:
        wanted = [s.strip() for s in args.explicit.split(",") if s.strip()]
        missing = [w for w in wanted if w not in chars]
        if missing:
            print(f"cast-from-topic: unknown cast IDs: {missing}", file=sys.stderr)
            return 1
        cast = [chars[w] for w in wanted]
    else:
        cast = [
            c for c in manifest.get("characters", [])
            if c.get("active") and c.get("role") == "host"
        ]

    if not cast:
        print("cast-from-topic: no active hosts in manifest", file=sys.stderr)
        return 1

    json.dump({"cast": cast}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
