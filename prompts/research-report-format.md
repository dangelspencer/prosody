# Research report format

This is the shape `prosody-script --research-report` expects. Reports
in this shape map cleanly onto the scene's `sources[]` array, which is
what show notes render and what every factual claim in the dialogue
cites.

The format is a convention, not a hard schema — Claude reads arbitrary
markdown, so an off-spec report will still work. But the closer your
report sits to this template, the better the resulting scene cites,
and the less Claude has to guess.

You can paste this whole file into Deep Research (or any deep research
agent) as part of the prompt, asking it to produce a report in this
exact shape on your topic.

## Template

```markdown
# <topic title>

## Summary

<Two to four paragraphs synthesizing the topic. State the central
claim, the most important context, and the strongest specific facts
the script can lean on. This section is for orientation; the Sources
section is where citable facts live.>

## Key facts

- <One-sentence fact, ideally with a number, name, or date.>
- <Another concrete fact. Aim for surprising or load-bearing claims,
  not bland summaries.>
- <Six to twelve total is a healthy range.>

## Sources

### <Source title — usually the article or paper title>

- URL: https://example.com/full/path
- Publisher: <e.g. "The New York Times", "arXiv", "Reuters">
- Accessed: <YYYY-MM-DD>
- Key facts pulled:
  - <Specific, citable claim from this source. Phrase it tightly
    enough that a host could read it aloud.>
  - <Another claim from the same source.>

### <Next source title>

- URL: https://...
- Publisher: ...
- Accessed: YYYY-MM-DD
- Key facts pulled:
  - ...
```

## Rules of thumb

- **Three sources minimum.** The scene schema requires at least three
  `sources[]` entries. Aim for five to ten.
- **Primary over secondary.** A government report, an academic paper,
  or a press release beats a news summary of the same. If both exist,
  list the primary source.
- **Concrete facts win.** "Graphite was discovered in Borrowdale in
  1564 when a tree fell over in a storm" is citable. "Graphite has a
  long history" is not.
- **One source = one section.** Don't combine sources. Each `###`
  heading becomes one `sources[]` entry with a stable id (`s1`, `s2`,
  ...) that lines can cite via `source_ids`.
- **Verbatim copy is fine.** The script-gen step will paraphrase for
  dialogue; the report itself should preserve the original wording so
  attribution stays clean.
- **Accessed date matters.** Use the date you actually fetched the
  page, formatted `YYYY-MM-DD`. It surfaces in show notes.

## What the script-gen step does with this

1. Builds the `sources[]` array from the `## Sources` section. Each
   `###` becomes one entry; the URL, publisher, accessed date, and
   key facts copy through.
2. Writes the script using the report's Summary + Key facts +
   per-source key facts as ground truth.
3. Every dialogue line that makes a non-trivial factual claim cites
   the relevant `source_id`.
4. Uses `WebSearch` only to fill small gaps the report doesn't cover.
   `WebFetch` is unavailable in report mode — assume Claude cannot
   read pages not already in the report.

If a claim isn't in the report and `WebSearch` can't confirm it
cheaply, the script-gen step drops the claim. That's the contract: the
report is the floor of what the script can say.
