#!/usr/bin/env python3
"""Measure the tempo grid for each test track with Beat This!.

For every track in $STEM_DIR (default ../stems/):
  - sum all stems to a mono mix, and sum the Drum Rack stems;
  - run Audio2Beats(final0, dbn=0) on both (module API, CLI fallback);
  - fit beat/downbeat grids by index->time regression;
  - snap BPM to the nearest integer when within 0.5 BPM;
  - write ../prep/<track>.grid.json (the exact file contestants read).

Also prints an agreement table (mix vs drums). No model judgement involved:
this is the deterministic part of the prep that contestants must not guess.
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

BENCH = Path(__file__).resolve().parent.parent
TRACKS = Path(os.environ.get("STEM_DIR", str(BENCH.parent / "stems")))
PREP = BENCH / "prep"
PREP.mkdir(exist_ok=True)


def beat_this(audio_path):
    """Return (beats_s, downbeats_s) arrays via module API or CLI."""
    try:
        from beat_this.inference import File2Beats

        model = File2Beats(checkpoint_path="final0", device="cpu", dbn=False)
        beats, downbeats = model(str(audio_path))  # verified empirically:
        # return 1 has ~4x events at beat spacing, return 2 at bar spacing
        # (File2File's local variable names are swapped; ignore them.)
        return np.asarray(beats, float), np.asarray(downbeats, float)
    except Exception as e:
        print(f"  module API failed ({e}); falling back to CLI", file=sys.stderr)
    out = subprocess.run(
        [sys.executable, "-m", "beat_this.inference",
         "--checkpoint", "final0", "--dbn", "0", str(audio_path)],
        capture_output=True, text=True, check=True,
    ).stdout
    beats, downbeats = [], []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            t = float(parts[0])
            beats.append(t)
            if parts[1] == "1":
                downbeats.append(t)
    return np.array(beats), np.array(downbeats)


def fit_grid(beats, downbeats):
    idx = np.arange(len(beats))
    if len(beats) < 2:
        return {"bpm_fitted": None, "sec_per_bar_fitted": None, "beats_per_bar": 4,
                "first_downbeat_sec": None, "grid_offset_sec_phase": 0.0,
                "n_beats": len(beats), "n_downbeats": len(downbeats),
                "beat_times": [round(float(x), 4) for x in beats],
                "downbeat_times": [round(float(x), 4) for x in downbeats],
                "note": "tracker returned <2 beats"}
    slope_b, _ = np.polyfit(idx, beats, 1)
    bpm_fit = 60.0 / slope_b
    if len(downbeats) >= 2:
        didx = np.arange(len(downbeats))
        slope_db, intercept_db = np.polyfit(didx, downbeats, 1)
        sec_per_bar_fit = slope_db
        beats_per_bar = int(round(sec_per_bar_fit / slope_b)) or 4
        offset_sec = float(intercept_db % sec_per_bar_fit) if sec_per_bar_fit > 0 else 0.0
    else:
        sec_per_bar_fit, beats_per_bar, offset_sec = 4 * slope_b, 4, 0.0
    return {
        "bpm_fitted": round(float(bpm_fit), 3),
        "sec_per_bar_fitted": round(float(sec_per_bar_fit), 4),
        "beats_per_bar": beats_per_bar,
        "first_downbeat_sec": round(float(downbeats[0]), 4) if len(downbeats) else None,
        "grid_offset_sec_phase": round(offset_sec, 4),
        "n_beats": len(beats), "n_downbeats": len(downbeats),
        "beat_times": [round(float(x), 4) for x in beats],
        "downbeat_times": [round(float(x), 4) for x in downbeats],
    }


def sum_stems(paths, out_path):
    data = None
    sr = None
    for p in paths:
        a, s = sf.read(p, dtype="float32", always_2d=True)
        sr = s
        mono = a.mean(axis=1)
        data = mono.copy() if data is None else data + mono
    sf.write(out_path, data, sr)
    return out_path, sr


def process(track_dir):
    slug = track_dir.name.lower().replace(" ", "-")
    wavs = sorted(track_dir.glob("*.wav"))
    mix_path = PREP / f"_mix_{slug}.wav"
    _, sr = sum_stems(wavs, mix_path)
    info = sf.info(wavs[0])
    drums = [w for w in wavs if "Drum Rack" in w.name]
    runs = {}
    for label, path in [("mix", mix_path)]:
        b, d = beat_this(path)
        runs[label] = fit_grid(b, d)
    if drums:
        dpath = PREP / f"_drums_{slug}.wav"
        sum_stems(drums, dpath)
        b, d = beat_this(dpath)
        runs["drum_rack_sum"] = fit_grid(b, d)

    mix = runs["mix"]
    bpm_snapped = int(round(mix["bpm_fitted"]))
    sec_per_bar = 240.0 / bpm_snapped
    duration = info.frames / info.samplerate
    # Handed offset is 0: Ableton one-file-per-track renders start at bar 1
    # (= sample 0, the only thing current stem_arranger.py can express).
    # The tracker's raw phase stays in tracker_runs for transparency; on
    # sparse intros it is often tracker error, not a real pickup offset.
    offset = 0.0
    total_bars = int(duration // sec_per_bar)
    agree = None
    if "drum_rack_sum" in runs and runs["drum_rack_sum"].get("bpm_fitted"):
        a, b = mix["bpm_fitted"], runs["drum_rack_sum"]["bpm_fitted"]
        agree = bool(abs(a - b) / a < 0.005)
    # librosa witness (BPM only, no downbeats) — recorded, not handed over
    librosa_bpm = None
    try:
        import librosa

        y, _ = librosa.load(str(mix_path), sr=22050, mono=True)
        t, _b = librosa.beat.beat_track(y=y, sr=22050, units="time")
        librosa_bpm = round(float(np.atleast_1d(t)[0]), 1)
    except Exception as e:
        print(f"  librosa witness failed: {e}", file=sys.stderr)
    fit_ok = (mix["beats_per_bar"] == 4
              and abs(mix["bpm_fitted"] - bpm_snapped) <= 0.5)
    if agree:
        confidence = "mix_drums_agree"
    elif fit_ok:
        confidence = "beat_this_fit_ok"
    else:
        confidence = "low_confidence_review"
    grid = {
        "track_dir": track_dir.name,
        "duration_s": round(duration, 3),
        "sr": sr,
        "bpm_snapped": bpm_snapped,
        "bpm_fitted": mix["bpm_fitted"],
        "beats_per_bar": 4,  # tool contract: stem_arranger assumes 4/4
        "tracker_beats_per_bar": mix["beats_per_bar"],
        "librosa_witness_bpm": librosa_bpm,
        "grid_offset_sec": 0.0,
        "tracker_phase_sec_raw": mix["grid_offset_sec_phase"],
        "grid_offset_samples": int(round(offset * sr)),
        "total_bars": total_bars,
        "grid_confidence": confidence,
        "tracker_runs": runs,
        "method": "beat-this final0 (dbn=0), index regression; BPM snapped to int",
    }
    dest = PREP / f"{slug}.grid.json"
    dest.write_text(json.dumps(grid, indent=2))
    print(f"{track_dir.name}: {bpm_snapped} BPM (fitted {mix['bpm_fitted']}), "
          f"{mix['beats_per_bar']}/4, offset {offset:.3f}s, {total_bars} bars, "
          f"confidence={grid['grid_confidence']} -> {dest.name}")
    return grid


def main():
    only = sys.argv[1:] or None
    for d in sorted(p for p in TRACKS.iterdir() if p.is_dir()):
        if only and d.name not in only:
            continue
        print(f"== {d.name}")
        process(d)


if __name__ == "__main__":
    main()
