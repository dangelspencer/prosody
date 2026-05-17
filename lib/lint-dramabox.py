"""
lint-dramabox — encode DramaBox prompt-format failure modes as hard rules.

Reads a scene.json. For each lines[].prompt, applies the rules below.

HARD RULES (errors, exit 1):
  R1. Prefix grammar: prompt must open with one of
      - "A (man|woman) speaks ..."
      - "(He|She|They) <verb> ..."
      - "(Name) <verb-with-speaks-grammar> ..."  -- only when Name is a cast.name
      Anything else gets vocalized (see docs/notes/v1-learnings.md §1).
  R2. Prompt must end at a closing quote (no trailing speaker description).
  R3. Must contain at least one quoted dialogue section.
  R4. Forbidden words inside quotes: ahem, pfft, sigh(s), gasp(s), cough(s).
  R5. No markdown punctuation: *, _, `, # anywhere in prompt.
  R6. Split laughs: 'Ha ha', 'ha ha' etc. should be 'Hahaha'.
  R7. Gender consistency: if speaker is female, outside-quotes must not
      contain he, him, his, man, boy, guy. Mirror for male.

WARNINGS (printed, not fatal):
  W8. Bare lowercase acronyms inside quotes (ffmpeg, jq, json, api, mp3, llm, tts).

Usage:
    python lib/lint-dramabox.py path/to/scene.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

FORBIDDEN_IN_QUOTES = re.compile(
    r"\b(ahem|pfft|sighs?|gasps?|coughs?)\b", re.IGNORECASE
)
MARKDOWN_CHARS = re.compile(r"[*_`#]")
SPLIT_LAUGH = re.compile(r"\b[Hh]a([ \-][Hh]a)+\b")
BARE_ACRONYMS = re.compile(
    r"\b(ffmpeg|jq|json|api|mp3|llm|tts|cli|sql|http|https|url|sdk|gpu|cpu|ram|ssh)\b"
)

# AI-dialogue-slop tells. Each is a warning (non-fatal); these catch
# regressions even after the system prompt is tuned. Sourced from the
# craft rules in prompts/research-prefix.md plus working-podcaster
# critiques (Transom, "talk-normal" anti-slop guide).

# Bare acknowledgment-token openers — line begins with these as a
# complete thought. We match the phrase + terminal punctuation (so
# "Right now we live in 2026" doesn't false-positive but "Right. So..."
# does).
SLOP_OPENERS = re.compile(
    r"^(That'?s fascinating|That'?s interesting|Speaking of which|"
    r"Interesting point|Great question|That'?s a great question|"
    r"Right|Exactly|Absolutely|Indeed|Precisely)[\s.,!?]",
    re.IGNORECASE,
)

# Spoken meta — hosts naming structure out loud.
SLOP_META = re.compile(
    r"\b(common misconception check|let'?s recap|let me recap|"
    r"to recap|to summarize|the takeaway here is|the takeaway is|"
    r"as we discussed earlier|as I mentioned (earlier|before)|"
    r"in other words|moving on,|next up,)",
    re.IGNORECASE,
)

# Narrow contrast-cliché pattern: "it's not X, it's Y" / "this isn't
# just X — it's Y". The single loudest AI-dialogue tell when used
# structurally. Narrow regex on purpose; broader matching false-
# positives on natural usage.
SLOP_CONTRAST = re.compile(
    r"\b("
    r"it'?s not|it isn'?t|"
    r"this is not|this isn'?t|"
    r"that'?s not|that isn'?t|"
    r"these are not|these aren'?t|"
    r"they'?re not|they aren'?t"
    r")\s+(just\s+)?[\w'\s,]{2,40}[,—–-]\s*"
    r"(it'?s|they'?re|that'?s|this is|these are)\b",
    re.IGNORECASE,
)

MALE_TOKENS = re.compile(r"\b(he|him|his|man|boy|guy)\b", re.IGNORECASE)
FEMALE_TOKENS = re.compile(r"\b(she|her|hers|woman|girl|gal)\b", re.IGNORECASE)

PRONOUN_OPENER = re.compile(r"^(He|She|They)\s+\w+")
A_GENDER_SPEAKS = re.compile(r"^A\s+(man|woman)\s+speaks\b", re.IGNORECASE)


def _split_in_out_quotes(prompt: str) -> tuple[str, list[str]]:
    """Return (outside_quotes_concat, [inside_quotes,...])."""
    inside: list[str] = []
    outside_parts: list[str] = []
    cur: list[str] = []
    in_q = False
    for ch in prompt:
        if ch == '"':
            if in_q:
                inside.append("".join(cur))
            else:
                outside_parts.append("".join(cur))
            cur = []
            in_q = not in_q
            continue
        cur.append(ch)
    if not in_q:
        outside_parts.append("".join(cur))
    else:
        # Unterminated — caller will catch via R2/R3
        inside.append("".join(cur))
    return ("".join(outside_parts), inside)


def _check_prefix(prompt: str) -> tuple[str | None, str | None]:
    """Return (error, warning) — at most one of each.

    Per docs/notes/v2-learnings.md §1: only `A (man|woman) speaks <adverb>,`
    is empirically 100% reliable as the OPENING prefix. Pronoun-verb
    openers (`She pauses,`) leak stochastically; we still allow them but
    warn so the user knows the risk. Any other shape is an error.
    """
    if A_GENDER_SPEAKS.match(prompt):
        return (None, None)
    if PRONOUN_OPENER.match(prompt):
        return (
            None,
            "pronoun-verb opener — v2 listening showed these leak into "
            "audio stochastically; safer to use 'A (man|woman) speaks "
            "<adverb>,' form",
        )
    return (
        "prefix grammar — opener must be 'A (man|woman) speaks <adverb>, ...'",
        None,
    )


def _lint_line(line: dict, speaker: dict | None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    prompt = line.get("prompt", "")
    if not prompt:
        errors.append("prompt is empty")
        return errors, warnings

    # R5: markdown punctuation
    if MARKDOWN_CHARS.search(prompt):
        errors.append("contains markdown punctuation (*, _, `, #)")

    # R3: must contain a quoted section
    n_quotes = prompt.count('"')
    if n_quotes < 2:
        errors.append("missing dialogue — no quoted section found")

    # R2: must end at a closing quote
    stripped = prompt.rstrip()
    if not stripped.endswith('"'):
        errors.append("trailing speaker description — prompt must end at a closing quote")

    # R1: prefix grammar (canonical-only is enforced; pronoun-verb opener warns)
    err, warn = _check_prefix(prompt)
    if err:
        errors.append(err)
    if warn:
        warnings.append(warn)

    outside, inside_list = _split_in_out_quotes(prompt)
    inside_joined = " ".join(inside_list)

    # R4: forbidden words inside quotes
    m = FORBIDDEN_IN_QUOTES.search(inside_joined)
    if m:
        errors.append(f"forbidden vocalization inside quotes: {m.group(0)!r}")

    # R6: split laughs anywhere
    m = SPLIT_LAUGH.search(prompt)
    if m:
        errors.append(f"split laugh {m.group(0)!r} — use 'Hahaha' instead")

    # R7: gender consistency (outside-quotes only)
    if speaker:
        gender = (speaker.get("voice_attributes") or {}).get("gender")
        if gender == "female":
            m = MALE_TOKENS.search(outside)
            if m:
                errors.append(
                    f"gender mismatch — female speaker but outside-quotes contains {m.group(0)!r}"
                )
        elif gender == "male":
            m = FEMALE_TOKENS.search(outside)
            if m:
                errors.append(
                    f"gender mismatch — male speaker but outside-quotes contains {m.group(0)!r}"
                )

    # W8: bare acronyms (warning)
    for am in BARE_ACRONYMS.finditer(inside_joined):
        warnings.append(f"bare acronym {am.group(0)!r} will be vocalized as a word")

    # W9: AI-dialogue slop — bare acknowledgment-token opener
    first_quote = inside_list[0].lstrip() if inside_list else ""
    m = SLOP_OPENERS.match(first_quote)
    if m:
        warnings.append(
            f"slop: dialogue opens with acknowledgment-token {m.group(1)!r} — "
            f"latch onto a noun from the previous line instead"
        )

    # W10: spoken meta
    m = SLOP_META.search(inside_joined)
    if m:
        warnings.append(
            f"slop: spoken segment marker {m.group(0)!r} — make the transition "
            f"a callback or pushback instead"
        )

    # W11: not-X-it's-Y contrast cliché
    m = SLOP_CONTRAST.search(inside_joined)
    if m:
        warnings.append(
            f"slop: not-X-it's-Y contrast {m.group(0)!r} — the single loudest "
            f"AI-dialogue tell; rewrite without the contrast structure"
        )

    return errors, warnings


def lint(scene_path: Path) -> int:
    try:
        scene = json.loads(scene_path.read_text())
    except json.JSONDecodeError as e:
        print(f"lint-dramabox: scene is not valid JSON: {e}", file=sys.stderr)
        return 1

    cast_by_id = {c["id"]: c for c in scene.get("cast", []) if isinstance(c, dict) and "id" in c}

    total_errors = 0
    total_warnings = 0
    for i, line in enumerate(scene.get("lines", [])):
        speaker = cast_by_id.get(line.get("speaker"))
        errors, warnings = _lint_line(line, speaker)
        for w in warnings:
            print(f"lint-dramabox: line {i}: warning: {w}", file=sys.stderr)
            total_warnings += 1
        for e in errors:
            print(f"lint-dramabox: line {i}: {e}", file=sys.stderr)
            total_errors += 1

    if total_errors:
        print(f"lint-dramabox: FAIL  {total_errors} error(s), {total_warnings} warning(s)",
              file=sys.stderr)
        return 1
    print(f"lint-dramabox: OK    0 errors, {total_warnings} warning(s)", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", type=Path)
    args = ap.parse_args()
    if not args.scene.exists():
        print(f"lint-dramabox: no such file: {args.scene}", file=sys.stderr)
        return 1
    return lint(args.scene)


if __name__ == "__main__":
    sys.exit(main())
