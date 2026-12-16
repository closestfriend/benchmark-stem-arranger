# Results — stem-arranger free-model benchmark (2026-12-10/11)

5 contestants × 3 tracks × 3 variations (extended/radio/ambient) = 45 arrangements.
All runs $0 reported cost (OpenRouter free tier, price caps enforced).
Raw data: `scores/scores.json` (mechanical + diversity), `scores/oyente.json`
(blind verdicts), `scores/oyente_map.json` (clip→model map, kept out of prompts),
`scores/model_smoke.json`, per-cell `runs/<model>/<track>/transcript.jsonl`.

## Contestants

| Model | Status |
|---|---|
| nvidia/nemotron-3-ultra-550b-a55b:free | completed 3/3 |
| nvidia/nemotron-3.5-super-vl:free | completed 3/3 |
| nvidia/nemotron-3.5-lightning:free | completed 3/3 (reserve promoted; see below) |
| nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free | completed 3/3 |
| recursive/flint-v1.1:free | completed 3/3 (artefacts valid; 2 cells hit turn cap) |
| google/gemma-4-31b-it:free | **failed**: HTTP 429 upstream rate-limit on all 3 cells, 0 turns. Attempts kept under runs/google-gemma-4-31b-it/ |

Judge (not a contestant): meta/muse-ember-1.1:free via Oyente/auralis — the only
free audio-capable model with JSON mode in the Auralis catalog.

## Mechanical validity (deterministic, harness/score.py)

**45/45 arrangements valid** across the five completing models: bars within
1..total_bars, all stem keys exist, no clamping, no silent rendered sections.
Only blemish: Lightning included silent stems inside sections 8 times
(track-a ambient ×1, track-b extended ×1 + ambient ×1, track-c extended ×5 +
ambient ×2 counts of stem-inclusions); everyone else 0.

Coverage (distinct stems used / all stems incl. silent ones): track-a max possible
0.417 (7 of 12 stems are digitally silent) — Ultra/Super-VL/Flint extended hit it.
Track B tracks: 0.636 max reached by Ultra/Super-VL/Nano/Flint extended.

## Diversity (deterministic)

Cross-model section-set Jaccard (identical prompt/tools/grid/tags):
track-a 0.017–0.062, track-b 0.029–0.055, track-c 0.056–0.099 by variation.
**The scripts are deterministic; the arrangements are not** — models converge
almost never on the same sections. Same-model consistency across the duplicate
track-b pair is likewise ~0 (confounded: Beat This! handed the pair different
BPMs, 46 vs 53, both low-confidence).

## Creative scores (Oyente blind, Muse Ember judge, 100 s excerpts)

| Model | ARRANGEMENT_FIT | STRUCTURE | TRANSITIONS | ENERGY_ARC | OVERALL | n |
|---|---|---|---|---|---|---|
| nemotron-3.5-lightning | 4.44 | 4.11 | 4.33 | 3.44 | **4.22** | 9/9 |
| nemotron-3.5-super-vl | 4.00 | 4.00 | 3.67 | 3.78 | 3.89 | 9/9 |
| nemotron-3-ultra-550b | 3.89 | 3.78 | 3.22 | 3.44 | 3.78 | 9/9 |
| nemotron-3-nano-omni-30b | 3.11 | 3.56 | 3.00 | 3.22 | 3.44 | 9/9 |
| recursive/flint-v1.1 | 3.43 | 3.57 | 3.57 | 3.00 | 3.43 | 7/9* |

*Flint track-c extended+ambient verdicts returned prose with no rating lines
twice (judge summaries are negative: "does not yet function as extended…",
"disjointed sequence"), so Flint's mean is if anything optimistic.
By variation: ambient OVERALL 4.07 > radio 3.80 > extended 3.43 — extended
mixes are where judges saw the weakest arcs (long quiet intros, abrupt joins).
By track: track-b 3.92 ≈ track-a 3.83 ≈ track-c 3.64 — the low-confidence
grids did not prevent coherent renders, but bar alignment to the true tempo
on track-b remains unverified (no .als available; estimators disagreed:
Beat This! 46/53, librosa 117.5, median-gap ~75–81).

Judge is harsh overall (range 2–6, mean ~3.8/10): treat as relative taste
signal, not absolute quality. Single judge, first-100s excerpts only.

## Process observations (transcripts)

- Round 1 exposed a harness bug: reasoning models burned the 4096-token budget
  thinking (finish_reason=length, empty output) and were misread as finished.
  Fixed: 16384 max_tokens + completion gate (non-empty variations + renders +
  NOTES.md must exist, else nudge). Re-runs then completed normally.
- Super-VL: most economical (9–11 turns, ~190k prompt tokens/cell).
  Flint: most expensive (26–30 turns, ~1.1–1.3M prompt tokens/cell; spends many
  turns on its own shell analysis scripts before writing).
  Ultra track-c and Lightning track-a hit the 30-turn cap with valid artefacts.
- All 15 completing cells reported cost $0.

## Caveats

- One judge, one prompt, temp 0.2; Oyente verdicts are taste, kept separate
  from mechanical scores by design.
- Track B grids low-confidence (see above); track-a grid fit is clean (90 BPM).
- CLAP role tiers provisional (unpublished thresholds); models were told so.
- Free-provider tool-calling reliability varies (404s without relaxed routing
  for Flint/Nano-Omni; Gemma 429). Transcripts are the reproducibility record;
  seeds are pinned but not guaranteed by providers.

## Replicate on Codex / Claude Code

Same prompt pack (`prompt/SYSTEM.md` → `AGENTS.md`, rendered `prompt/TASK.md`),
same `prep/*.grid.json` + `prep/*.tags.json`, same workspace layout
(`agent_loop.py --dry-run` builds it). Score with `harness/score.py` and
`harness/oyente_score.py` unchanged. See ../README.md.
