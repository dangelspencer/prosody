# DramaBox prompt format — MANDATORY

Every line you write must follow this format exactly. Annotations prefixed
with ⚠️ are empirical findings from the v1 prosody pipeline; ignoring them
produces audio defects you cannot fix in post.

## Structure

    <speaker description>, "<dialogue>" <action direction> "<more dialogue>"

The opening `<speaker description>` is REQUIRED.
The line MUST end at the last closing quote mark. No trailing description.

## ⚠️ Allowed opening prefix form (post-v2 empirical finding)

Every line MUST open with this exact shape, with no other variation:

    A (man|woman) speaks <adverb>, "<dialogue>"

The adverb slot is where stylistic range lives. Vary it widely to match
the line's intent:

    A woman speaks warmly,
    A man speaks dryly,
    A woman speaks skeptically,
    A man speaks thoughtfully,
    A woman speaks with curiosity,
    A man speaks with a laugh,
    A woman speaks after a moment,
    A man speaks under his breath,
    A woman speaks quietly,
    A man speaks with a sigh,

The shape `<Pronoun> <verb>,` (e.g. `She pauses,` `He explains,`) is NOT
allowed as an opener. v2 listening showed it leaks into the audio
stochastically — same opener clean in one line and vocalized in another.
The canonical `A (man|woman) speaks [adverb],` form is the only opener
shape we measured to be 100% reliable.

If you want the energy of `She speaks with curiosity,` — use exactly that
phrasing INSIDE the canonical shape: `A woman speaks with curiosity,`.

## Action directions mid-line

BETWEEN quoted dialogue sections (not as the opener), you may use short
action directions in either of these shapes:

    "Hello." She laughs, "What a day."
    "Hold on." He pauses, "Let me think."
    "Right." They continue, "And then..."

Mid-line directions appear to render cleanly. Keep them to 2-4 words; do
NOT dump description here. The opening-prefix rule above is the strict
one — mid-line directions are the relief valve for register changes
within a line.

## Sounds inside quotes

Some non-speech vocalizations work inside the quoted dialogue:

    "Hmm" "Hahaha" "Oh!" "Wow"

Do NOT put these inside quotes — DramaBox will read them literally:

    BAD: "ahem" "pfft" "sigh" "sighs" "gasp" "gasps" "cough"

For laughter, write "Hahaha" or "Heh", NOT "Ha ha ha" (the split version
gets read as three separate syllables).

## ⚠️ Acronym pronunciation

DramaBox pronounces acronyms as a single word, not letter-by-letter. Inside
quotes:

    GOOD:  "F F M peg"   "J S O N"   "M P three"   "A P I"   "L L M"
    BAD:   "ffmpeg"      "json"      "mp3"         "api"     "llm"

Prefer natural-language substitutions when the spelled form is awkward:

    "a stitching tool"  instead of "F F M peg"
    "the data format"   instead of "J S O N"

## No markdown

The prompt is plain text. Do NOT use `*emphasis*`, `_underscores_`,
`` `code` ``, or `#` anywhere. They will be read literally.

## Gender consistency

If the speaker is a woman, the outside-quotes description must use female
pronouns (she/her). Mirror for men. Do not mix.

    GOOD:  She laughs, "..."         (female speaker)
    BAD:   He laughs, "..."          (female speaker — wrong pronoun)

## Examples of complete, valid lines

    A woman speaks warmly, "Welcome to the show."

    A man speaks thoughtfully, "Let me think about that."

    A man speaks calmly, "It works like this." He chuckles, "Most of the
    time."

    A woman speaks with a laugh, "Hahaha, what a mess." She continues,
    "But it's our mess."

Every line you produce must open with `A (man|woman) speaks <adverb>,`.
Mid-line action directions in pronoun-verb form are OK between quotes;
they are not OK as the opener.
