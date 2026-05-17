# DramaBox prompt format — MANDATORY

Every line you write must follow this format exactly. Annotations prefixed
with ⚠️ are empirical findings from the v1 prosody pipeline; ignoring them
produces audio defects you cannot fix in post.

## Structure

    <speaker description>, "<dialogue>" <action direction> "<more dialogue>"

The opening `<speaker description>` is REQUIRED.
The line MUST end at the last closing quote mark. No trailing description.

## ⚠️ Allowed speaker-description forms

Only TWO grammars reliably stay out of the audio. Use one of these to open
every line:

    GOOD:   A (man|woman) speaks [adverb],   ← canonical DramaBox form
    GOOD:   (He|She|They) <verb>,            ← pronoun + any verb

    BAD:    A (man|woman) <non-speaks verb>, ← gets vocalized into the audio
            e.g. "A woman responds with curiosity,"  ← DO NOT WRITE THIS

If you want to express "responds with curiosity" or "explains" or "asks",
use the pronoun form: "She responds with curiosity," — NOT "A woman responds
with curiosity,". The asymmetry is real; we measured it.

## Action directions mid-line

Between dialogue sections you can use short action directions in the same
two grammars:

    "Hello." She laughs, "What a day."
    "Hold on." He pauses, "Let me think."
    "Right." They continue, "And then..."

Action directions are NOT a place to dump description. Keep them to 2-4 words.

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

    He pauses, "Let me think about that."

    A man speaks calmly, "It works like this." He chuckles, "Most of the
    time."

    She laughs, "Hahaha, what a mess." She continues, "But it's our mess."

Every line you produce must look like one of these in shape.
