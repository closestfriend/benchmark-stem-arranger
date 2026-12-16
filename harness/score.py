#!/usr/bin/env python3
"""Deterministic scoring of benchmark runs (no LLM judgement here).

For every runs/<model>/<track>/ workspace:
  - import its arrangements.py (same mechanism stem_arranger uses);
  - validate structure against grid.json (bars in range, stems exist);
  - check per-section stem audibility and rendered-section silence;
  - verify the duration identity (bars x 240/BPM minus crossfades);
  - emit mechanical metrics per variation + cross-model diversity stats.

Creative quality is scored separately by Oyente blind listening
(harness/oyente_score.py) and the NOTES.md rationale rubric. This script
answers only: did it render, is it valid, and how much do the models'
arrangements actually differ from each other?
"""
import importlib.util
import json
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

BENCH = Path(__file__).resolve().parent.parent
RUNS = BENCH / "runs"
PREP = BENCH / "prep"
sys.path.insert(0, os.environ.get("STEM_ARRANGER_DIR", str(BENCH.parent / "stem-arranger")))
import stem_arranger as sa  # noqa: E402

VARIATIONS = ["extended", "radio", "ambient"]


def load_arrangements(ws):
    spec = importlib.util.spec_from_file_location("cand_arrangements", ws / "arrangements.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, "ARRANGEMENTS")


def score_run(ws, grid):
    stems, sr = sa.load_stems(ws / "stems")
    bpm = grid["bpm_snapped"]
    total_bars = grid["total_bars"]
    spb = sa.samples_per_bar(sr, bpm)
    frames = next(iter(stems.values())).shape[0]
    out = {"errors": [], "variations": {}}
    try:
        arr = load_arrangements(ws)
    except Exception as e:
        out["errors"].append(f"arrangements import failed: {e}")
        return out
    for name in VARIATIONS:
        v = arr.get(name)
        rec = {"valid": True, "problems": []}
        if not v:
            rec.update(valid=False, problems=[f"missing/empty variation '{name}'"])
            out["variations"][name] = rec
            continue
        signature = []
        distinct = set()
        silent_stem_hits = 0
        section_peaks = []
        total_section_bars = 0
        clamped = False
        for i, sec in enumerate(v):
            try:
                (s, e), names = sec["source_bars"], sec["stems"]
            except Exception as ex:
                rec["problems"].append(f"section {i}: malformed ({ex})")
                continue
            if not (1 <= s <= e <= total_bars):
                clamped = True
                rec["problems"].append(f"section {i}: bars {s}..{e} outside 1..{total_bars}")
            unknown = [n for n in names if n not in stems]
            if unknown:
                rec["problems"].append(f"section {i}: unknown stems {unknown}")
            if not names:
                rec["problems"].append(f"section {i}: empty stems list")
            ss, ee = sa.bar_range_to_samples(s, e, sr, bpm)
            if ee > frames:
                clamped = True
            for n in names:
                if n in stems:
                    seg = stems[n][ss:min(ee, frames)]
                    if seg.size and float(np.max(np.abs(seg))) < 1e-4:
                        silent_stem_hits += 1
            distinct.update(names)
            total_section_bars += (e - s + 1)
            signature.append(((s, e), tuple(sorted(names))))
            try:
                rendered = sa.render_section(stems, sec, sr, bpm)
                section_peaks.append(float(np.max(np.abs(rendered))) if rendered.size else 0.0)
            except Exception as ex:
                rec["problems"].append(f"section {i}: render failed ({ex})")
        xfade = round(5.0 / 1000 * sr)
        expected_samples = total_section_bars * spb - max(0, len(v) - 1) * xfade
        rec.update(
            valid=not rec["problems"] and not clamped,
            problems=rec["problems"],
            n_sections=len(v),
            total_bars_used=total_section_bars,
            expected_duration_s=round(expected_samples / sr, 3),
            distinct_stems_used=len(distinct),
            stem_coverage=round(len(distinct & set(stems)) / max(1, len(stems)), 3),
            mean_stems_per_section=round(float(np.mean([len(s["stems"]) for s in v])), 2),
            silent_stem_inclusions=silent_stem_hits,
            silent_sections=sum(1 for p in section_peaks if p < 1e-4),
            clamped=clamped,
            signature=[f"{s}-{e}:{'|'.join(ns)}" for (s, e), ns in signature],
            sections=[{"source_bars": list(sec["source_bars"]), "stems": sec["stems"],
                       "gain_db": sec.get("gain_db", 0.0),
                       "fade_in_ms": sec.get("fade_in_ms", 0.0),
                       "fade_out_ms": sec.get("fade_out_ms", 0.0)} for sec in v],
        )
        out["variations"][name] = rec
    return out


def jaccard(a, b):
    A, B = set(a), set(b)
    return round(len(A & B) / len(A | B), 3) if (A | B) else 1.0


def main():
    results = {}
    for ws in sorted(RUNS.glob("*/*/")):
        if not (ws / "arrangements.py").exists():
            continue
        model, track = ws.parent.name, ws.name
        grid = json.loads((PREP / f"{track}.grid.json").read_text())
        rec = score_run(ws, grid)
        results.setdefault(track, {})[model] = rec
        line = [f"{model} / {track}"]
        for name in VARIATIONS:
            r = rec["variations"].get(name, {})
            line.append(f"{name}:{'OK' if r.get('valid') else 'FAIL'}"
                        f"({r.get('total_bars_used', '?')} bars,"
                        f" {r.get('n_sections', '?')} sec,"
                        f" cov={r.get('stem_coverage', '?')})")
        print("  ".join(str(x) for x in line), flush=True)

    diversity = {}
    for track, models in results.items():
        diversity[track] = {}
        for name in VARIATIONS:
            pairs = {}
            for a, b in combinations(sorted(models), 2):
                sa_ = models[a]["variations"].get(name, {}).get("signature", [])
                sb_ = models[b]["variations"].get(name, {}).get("signature", [])
                if sa_ and sb_:
                    pairs[f"{a} vs {b}"] = jaccard(sa_, sb_)
            diversity[track][name] = pairs

    dest = BENCH / "scores" / "scores.json"
    dest.write_text(json.dumps({"runs": results, "diversity_jaccard": diversity}, indent=2))
    print(f"\nwrote {dest}")
    print("\nMean cross-model section-set Jaccard (1.0 = identical arrangements):")
    for track, by_var in diversity.items():
        for name, pairs in by_var.items():
            if pairs:
                print(f"  {track} {name}: {np.mean(list(pairs.values())):.3f} "
                      f"over {len(pairs)} model pairs")


if __name__ == "__main__":
    main()
