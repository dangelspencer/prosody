# prosody

A personal podcast generator. You give it a topic; it researches the topic
with Claude, writes a two-host script, renders the script to audio with
DramaBox on a remote GPU box, and stitches the result into a loudness-
normalized `episode.mp3` with show notes.

```bash
./prosody-script "what is a pencil"
./prosody-render episodes/2026-05-17-what-is-a-pencil/scene.json
```

That's the whole interface. The first command costs API credits (capped, default $3). The second runs locally + over SSH to the render box.

For episodes worth more research effort, point `prosody-script` at a pre-written report (e.g. from claude.ai Deep Research):

```bash
./prosody-script --research-report ./research/agent-harnesses.md \
  "agent harnesses in May 2026"
```

See [Report mode](#report-mode-bring-your-own-research) below.

## What's in the box

| Layer | What it does | Files |
|---|---|---|
| Script generation | `claude -p` with a JSON schema, system prompts, and the cast injected. Outputs a `scene.json` and `show-notes.md`. | `prosody-script`, `lib/generate-script.sh`, `prompts/*.md`, `schemas/scene.schema.json` |
| Gates | A JSON Schema for shape; `validate-scene.py` for cross-references; `lint-dramabox.py` for DramaBox prompt-format rules learned the hard way in v1. | `lib/validate-scene.py`, `lib/lint-dramabox.py` |
| Cast | Two hosts, voices committed in-repo, synced to the render box before each render. | `characters/manifest.json`, `characters/voices/*.wav` |
| Rendering | A warm DramaBox server on khazad takes one line at a time over a JSON-line stdin/stdout protocol; the orchestrator pulls each wav back to the Mac. | `prosody-render`, `lib/render-scene.py`, `lib/dramabox-server.py` |
| Stitching | ffmpeg concat with inter-line silence + loudnorm to `-16 LUFS`. | `lib/stitch.sh` |

## Prerequisites

**Local (Mac):**

- `claude` CLI v2.1+ — install per [docs](https://docs.anthropic.com/en/docs/claude-code). Log in once: `claude /login`.
- `jq`, `python3` (3.11+), `ffmpeg`, `bash`. Already on most dev Macs; `brew install jq ffmpeg` if not.

**Remote (the render box, "khazad"):**

- An AMD Strix Halo / gfx1151 machine reachable over SSH at the address in `PROSODY_REMOTE` (default `sdangel@172.16.1.61`).
- ROCm 7.2+ and the [DramaBox](https://github.com/resemble-ai/DramaBox) prerequisites. Provision once with:

  ```bash
  ssh sdangel@172.16.1.61 'bash -s' < scripts/bootstrap-khazad.sh
  ```

  The bootstrap is idempotent. See `scripts/bootstrap-khazad.sh` for what it does and the two workarounds (bitsandbytes symlink, soundfile shim) it codifies.

## End-to-end workflow

### 1. Generate a script

```bash
./prosody-script "what is a pencil"
```

This:

1. Picks the cast (`lib/cast-from-topic.py` returns every active host from `characters/manifest.json`).
2. Calls `claude -p` with `prompts/dramabox-format.md` + `prompts/research-prefix.md` as the system prompt and the scene JSON Schema as `--json-schema`. Claude does web research, writes a 12-20 line script citing its sources.
3. Validates the result against the schema, then against `validate-scene.py` (refs + voice-file existence), then against `lint-dramabox.py` (prompt-format rules).
4. Renders `show-notes.md` from the scene with `lib/show-notes.sh`.

Output lands at `episodes/<YYYY-MM-DD>-<slug>/`:

```
episodes/2026-05-17-what-is-a-pencil/
├── cast.json          # cast picked for this episode
├── claude-raw.json    # raw claude -p response (for debugging)
├── scene.json         # the validated, lint-clean scene
└── show-notes.md      # transcript + cast + bibliography
```

Costs API credits. The default cap is $3.

#### Report mode: bring your own research

The in-script research (Claude with `WebSearch`/`WebFetch` during script gen) is good for daily-briefing-style episodes where speed matters more than depth. For episodes worth more effort, Deep Research in claude.ai (or any deep research agent) produces meaningfully better research — parallel searches, citation chasing several hops deep, conflict reconciliation — and the report is reusable as a standalone artifact.

```bash
./prosody-script --research-report ./research/agent-harnesses.md \
  "agent harnesses in May 2026"
```

When `--research-report` is provided:

1. The report is validated (exists, non-empty) and copied to `episodes/<slug>/research-report.md` so the episode is self-contained.
2. Script gen switches to a report-mode system prompt (`prompts/research-report-mode.md`) that treats the report as the source of truth.
3. The tool surface narrows to `WebSearch` only — no `WebFetch`, no `Read`. The report is inlined into the user message; Claude doesn't need to fetch or open files.
4. Every factual claim in the dialogue traces back to a source in the report.

See [`prompts/research-report-format.md`](prompts/research-report-format.md) for the expected report shape. The format is a convention, not a hard schema — but reports that follow it map cleanly onto the scene's `sources[]` array and produce better-cited episodes.

### 2. Render the audio

```bash
./prosody-render episodes/2026-05-17-what-is-a-pencil/scene.json
```

This:

1. Pushes the latest `lib/dramabox-server.py` to khazad.
2. Syncs `characters/voices/` to khazad (`tar | ssh tar -x` — one shot per render, idempotent).
3. Spawns the DramaBox warm server (~15 s init). Sends one JSON line per `scene.lines[]`. Pulls each rendered wav back to `episodes/<slug>/segments/`.
4. Stitches the wavs with `lib/stitch.sh` — ffmpeg concat with `pause_after_ms` of silence between lines, then `loudnorm` to `-16 LUFS`.

Output:

```
episodes/2026-05-17-what-is-a-pencil/
├── segments/
│   ├── 000_host_alice.wav
│   ├── 001_host_ben.wav
│   └── ...
├── concat.txt         # ffmpeg concat list
└── episode.mp3        # the final audio
```

A 12-line script takes roughly 25-40 min to render on the EVO-X2 (DramaBox model load + warm-start sustain).

**Resumable.** Per-line idempotency: if `segments/NNN_<speaker>.wav` already exists and is non-empty, the renderer skips that line. Delete the wav to force a re-render of one specific line.

## Configuration

Environment variables (all optional):

| Variable | Default | Effect |
|---|---|---|
| `PROSODY_BUDGET` | `3` | USD cap on the `claude -p` call. Hard ceiling — Claude exits if it would exceed. |
| `CAST` | unset (= all active hosts) | Comma-separated cast IDs to force-include. E.g. `CAST=host_alice ./prosody-script ...` for a solo episode. |
| `PROSODY_MODEL` | `opus` | Model alias passed to `claude -p`. |
| `PROSODY_REMOTE` | `sdangel@172.16.1.61` | SSH target for the render box. |

## Characters and voices

`characters/manifest.json` defines the cast. Each entry has both:

- `description` — physical/voice characterization. Shapes how `claude -p` writes the speaker-description prefix and which pronouns it uses.
- `personality` — behavior/perspective. Shapes *what* the character says.

`voice_ref` is a repo-relative path under `characters/voices/`. The WAVs are committed (they're small — ~600 KB each at 24 kHz mono 13 s) and synced to khazad before each render.

**Current voices are placeholders** — the bundled DramaBox samples (`female_american.wav`, `male_old_movie.wav`). For real podcast cadence, replace them with WPM-screened clips (~150–180 WPM) from LibriVox or similar. See [`docs/notes/v1-learnings.md`](docs/notes/v1-learnings.md) §2 — the voice reference dominates pacing, not just timbre.

To replace a voice:

1. Find a clean ~13 s segment of solo reading (LibriVox Advanced Search → Solo).
2. Convert to 24 kHz mono WAV:

   ```bash
   ffmpeg -i source.mp3 -ss <start> -t 13 -ar 24000 -ac 1 characters/voices/host_alice.wav
   ```

3. Update `wpm_measured` and `source` in `characters/manifest.json`.
4. Smoke-test with `./prosody-render scenes/hello-prosody.json` and listen.

## The prompt-format gauntlet (why the linter exists)

v1 listening surfaced three failure modes that you cannot fix in post:

1. **Prefix grammar.** `A woman responds with curiosity, "..."` gets vocalized into the audio. Only `A (man|woman) speaks ...,` and `(He|She|They) <verb>, ...` reliably stay out.
2. **Acronyms read as words.** `ffmpeg` becomes a single phonetic word, not "F-F-M-peg". Spell phonetically inside quotes or substitute natural language.
3. **Voice reference dominates cadence.** A slow reader bakes slow pacing into every line.

The linter (`lib/lint-dramabox.py`) enforces 1 and warns on 2. The voice manifest's `wpm_measured` field is where you document 3. Full empirical writeup in [`docs/notes/v1-learnings.md`](docs/notes/v1-learnings.md).

## Troubleshooting

**`claude -p` isn't logged in.** Run `claude /login` once per shell.

**Script-gen fails with "ERROR claude -p produced no usable scene".** Check `episodes/<slug>/claude-raw.json` for the actual response. The script probes `.result` / `.structured_output` / whole-payload for the structured output; if Claude Code changes its wrapper shape, patch the `jq` extraction in `lib/generate-script.sh`.

**`claude -p` exhausted its budget mid-research.** `--max-budget-usd` is a hard kill — when the cap is hit, Claude exits immediately with no warning to the model and no chance to finalize. If this fires before the scene is written, you've paid the budget for nothing. Bump it: `PROSODY_BUDGET=5 ./prosody-script "..."`. If it keeps firing at the same spend, Claude is over-researching; tighten `prompts/research-prefix.md` to cap web_fetch calls (e.g. "use at most 5 web_fetch calls total").

**Lint or validate fails on a generated scene.** Read the error, edit `prompts/research-prefix.md` to teach Claude the rule more emphatically, re-run. No auto-retry — by design, since each retry costs API credits.

**Render dies during warm-server init.** Check `~/prosody/logs/` on khazad for stderr. The most common cause is llama.cpp eating GPU memory; the spike documented coexistence works but is bursty.

**Sync step fails.** Confirm SSH works (`ssh sdangel@172.16.1.61 'echo ok'`) and that `~/prosody/characters/` is writable on the remote.

**`scp` / `rsync` blocked.** That's by design on the host. The renderer uses `tar | ssh tar -x` for transfers and `ssh cat` for individual files — both pass through.

## Layout

```
podcast-generator/
├── prosody-script           # topic → scene.json + show-notes.md
├── prosody-render           # scene.json → episode.mp3
├── characters/
│   ├── manifest.json
│   └── voices/*.wav
├── prompts/
│   ├── dramabox-format.md          # prompt-format rules (system prompt)
│   ├── research-prefix.md          # research + writing scaffold (default)
│   ├── research-report-mode.md     # research + writing scaffold (--research-report)
│   └── research-report-format.md   # expected shape of a user-supplied report
├── schemas/
│   └── scene.schema.json    # draft-07 JSON Schema for claude -p --json-schema
├── lib/
│   ├── generate-script.sh   # claude -p orchestrator
│   ├── cast-from-topic.py   # cast selection
│   ├── validate-scene.py    # semantic checks (refs, voice file existence)
│   ├── lint-dramabox.py     # prompt-format linter
│   ├── show-notes.sh        # jq → markdown
│   ├── render-scene.py      # local orchestrator for the warm server
│   ├── dramabox-server.py   # runs on khazad; JSON-line stdin protocol
│   └── stitch.sh            # ffmpeg concat + loudnorm
├── scenes/
│   └── hello-prosody.json   # canonical smoke-test scene (v1 acceptance)
├── scripts/
│   └── bootstrap-khazad.sh  # one-shot remote provisioner
├── episodes/                # output (gitignored)
└── docs/
    ├── brainstorms/
    ├── plans/
    ├── notes/               # v1-learnings, v2-implementation-status
    └── spikes/
```

## See also

- [`docs/notes/v1-learnings.md`](docs/notes/v1-learnings.md) — the three empirical findings from v1 listening that shape everything in v2.
- [`docs/notes/v2-implementation-status.md`](docs/notes/v2-implementation-status.md) — what's runnable today vs. what's outstanding (real LibriVox voices, end-to-end acceptance run).
- [`docs/spikes/dramabox-evox2.md`](docs/spikes/dramabox-evox2.md) — hardware feasibility writeup, ROCm/bitsandbytes/torchaudio workarounds.
- [`docs/plans/`](docs/plans/) — v1 (remote render pipeline) and v2 (script gen + cast + lint) plan documents.
