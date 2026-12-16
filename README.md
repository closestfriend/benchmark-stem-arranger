# Stem-arranger benchmark (free-model long-form test)

**Question:** with the *current* toolkit (`stem_arranger.py` + its skill
guidance), how well can free OpenRouter models arrange real stems — not just
validly, but as co-composers? Five explicit `:free` models × three tracks
(`track-a`, `track-b`, `track-c` in `$STEM_DIR/`) × three
variations (`extended`, `radio`, `ambient`) = 45 arrangements.

Two deterministic prep steps run *before* the models start, identically for
every contestant, so those guesses are removed from the test:

- **Grid** (`harness/prep_grid.py`): Beat This! (`final0`, dbn=0) on the stem
  sum and the Drum-Rack sum, index-regression fit, BPM snapped to int →
  `prep/<track>.grid.json`. Contestants must use `bpm_snapped`; they may not
  guess tempo.
- **Tags** (`harness/prep_tags.py`): soundfile DSP profile + LAION-CLAP
  (`laion/clap-htsat-fused`) zero-shot over deterministic 10 s excerpts →
  `prep/<track>.tags.json` with role scores/margins/tiers. Tiers are
  provisional (no published CLAP thresholds for music roles) — calibration
  on filename-hinted stems is part of the smoke tests, below.

Everything after that is the model's: read the tags/grid, write
`arrangements.py`, render, iterate, justify in `NOTES.md`.

## Determinism vs diversity (the honest split)

- **Deterministic:** prep (fixed excerpts/prompts/weights), rendering
  (sample-accurate given `arrangements.py` + BPM), and mechanical scoring
  (`harness/score.py`: validity, clamping, silent sections/stems, duration
  identity, coverage).
- **Intentionally stochastic:** the arrangements themselves. Prompt, tools,
  grid, and tags are identical for every model, but models differ in
  weights and sampling — `temperature`/`seed` are pinned in `models.json`
  for comparability, yet most free providers do not guarantee seed-level
  reproducibility. That variance is the measurement, not noise to hide:
  `score.py` reports cross-model section-set Jaccard per track/variation so
  you can see whether models converge on the same arrangement or genuinely
  compose differently. Mechanical validity and creative divergence are
  scored on separate axes (deterministic validators vs Oyente blind
  listening + NOTES.md rationale) precisely so a valid-but-timid
  arrangement can't masquerade as a strong one, or vice versa.

## Layout

```
benchmark-stem-arranger/
  prompt/SYSTEM.md   # system guidance == AGENTS.md in every workspace
  prompt/TASK.md     # per-track task template (harness renders it)
  harness/
    prep_grid.py     # Beat This! -> prep/*.grid.json
    prep_tags.py     # DSP + CLAP   -> prep/*.tags.json
    agent_loop.py    # OpenRouter tool-calling agent (1 model x 1 track)
    smoke_models.py  # tool-calling smoke test for candidate models
    score.py         # deterministic validators + diversity stats
    oyente_score.py  # blind Oyente judging of renders
  models.json        # the 5 contestants + sampling params (explicit :free ids)
  prep/              # grid/tags JSON (committed); mix wavs gitignored
  runs/<model>/<track>/   # sandboxes: symlinked stems, transcript.jsonl, outputs
  scores/            # model_smoke.json, scores.json, oyente verdicts
```

## Run it (OpenRouter agent loop)

```bash
cd benchmark-stem-arranger
uv sync                                   # py3.12 + beat-this + torch + transformers
uv run python harness/prep_grid.py        # -> prep/*.grid.json
uv run python harness/prep_tags.py        # -> prep/*.tags.json (downloads CLAP weights)
uv run python harness/smoke_models.py     # -> scores/model_smoke.json (pick 5 PASSes)
uv run python harness/agent_loop.py --model <id> --track track-a --dry-run
uv run python harness/agent_loop.py --model <id> --track track-a
# ... repeat for 5 models x 3 tracks (--force rebuilds a workspace)
uv run python harness/score.py            # -> scores/scores.json
uv run python harness/oyente_score.py --judge <audio-capable free id>
```

Guards: only explicit `provider/model:free` ids; OpenRouter provider price
caps pinned to 0; a run aborts if a nonzero cost is ever reported. The agent
loop caps turns/tool output, blocks writes into `stems/` and commands with
absolute paths outside the workspace or network tools, and logs everything
to `transcript.jsonl`. Free-tier rate limits may force retries/pauses — the
loop retries 429/5xx twice with backoff and then fails that run loudly;
re-run that one cell rather than loosening caps.

## Replicate on Codex / Claude Code (same benchmark, agentic harness)

The OpenRouter loop is one driver; the benchmark is the prompt pack +
workspace contract, which any agentic harness can execute:

1. Build a workspace exactly as `agent_loop.py --dry-run` does (or copy a
   finished `runs/<model>/<track>/` and delete its outputs/transcript):
   `AGENTS.md` ← `prompt/SYSTEM.md`; rendered `TASK.md`; `grid.json`;
   `tags.json`; `stem_arranger.py`; template `arrangements.py`;
   `stems/` (symlinks or copies of one track's WAVs).
2. Give the agent the workspace and say: follow `AGENTS.md`/`TASK.md`.
   (In Codex/Claude Code that is just: open the folder, paste the TASK.md
   text as the prompt — AGENTS.md is picked up natively.)
3. Ensure `python3 stem_arranger.py` works in that folder
   (`uv sync` in `benchmark-stem-arranger/` and put its `.venv/bin` first
   on PATH, or create a venv in the workspace with `soundfile numpy`).
4. Score the result with the same `harness/score.py` + `oyente_score.py`.
   Record harness + model + date alongside the transcript equivalent
   (Codex/Claude session log) in `runs/<model>/<track>/` for provenance.

## Scoring

1. **Mechanical (deterministic):** valid stem keys/bars, no clamping, no
   silent sections, duration identity, stem coverage, repetition reuse.
2. **Diversity (deterministic):** cross-model Jaccard of section signatures;
   total-bars spread per variation.
3. **Creative (Oyente, blind):** each render (mp3 preview, ≤120 s excerpt)
   is judged by an audio-capable model that is *not* a contestant, via the
   local Oyente/auralis CLI (`$OYENTE_DIR`), with a fixed
   rubric prompt and no contestant identity in the prompt or filename.
   Verdicts land in `scores/oyente.json`. Oyente scores are taste, not
   ground truth — report them next to, never merged into, axis 1.
4. **Rationale:** `NOTES.md` per run, read against the tags/activity data
   it cites. A brilliant render with fabricated justification still fails
   the co-composer test; an honest `unknown` beats an invented role.

## Smoke tests before the full run

1. `prep_grid.py` on one track: snapped BPM sane (integer, mix/drums agree)?
2. `prep_tags.py` calibration: do filename-hinted stems win their roles
   (`808_sub`→bass_808_sub, `Grand Piano`→keys_piano,
   `impact`→fx_riser_impact, `flute`→synth_lead_arp/guitar class)?
   If not, recalibrate tiers/prompts *before* any contestant sees tags.
3. `smoke_models.py`: contestant must actually emit tool calls.
4. One pilot cell (fastest passing model × `track-a`): transcript sane,
   renders valid, turn count/cost/time within budget.
5. `score.py` on the pilot: duration identity holds to the sample.

## Known limits

- CLAP tiers are provisional; no published stem-role benchmark exists.
- Beat This! fits assume a steady grid; rubato/sketchy tracks route to
  `grid_confidence: mix_only` and should be read by eye.
- Oyente excerpts are capped at 120 s; long extended mixes are judged on
  their first two minutes (recorded in `scores/oyente.json`).
- Free providers vary in tool-call reliability and may ignore `seed`;
  transcripts, not seeds, are the reproducibility record.
