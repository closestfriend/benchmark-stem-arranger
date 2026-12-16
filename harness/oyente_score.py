#!/usr/bin/env python3
"""Blind Oyente judging of benchmark renders.

For every valid run x variation:
  1. render a standardized mp3 preview from arrangements.py + grid BPM
     (same engine settings for all contestants);
  2. copy it to a neutral clip name (clip-001.mp3, ...) — the mapping to
     model/track/variation is kept in scores/oyente_map.json and is NOT
     shown to the judge (prompt and filename carry no contestant identity);
  3. send it (first 120 s) to ONE audio-capable judge model that is not a
     contestant, via the local Oyente/auralis CLI, with prompt/OYENTE_RUBRIC.md
     instantiated for the intended variation only;
  4. parse the five rating lines deterministically into scores/oyente.json.

Usage: uv run python harness/oyente_score.py --judge <provider/model:free>
Requires: OYENTE_DIR (Oyente checkout) with node_modules, ffmpeg, and an
OpenRouter key (loaded via agent_loop.load_key, never printed).
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.environ.get("STEM_ARRANGER_DIR", str(BENCH.parent / "stem-arranger")))
from agent_loop import load_key  # noqa: E402
import stem_arranger as sa  # noqa: E402

AURALIS = Path(os.environ.get("OYENTE_DIR", str(BENCH.parent / "oyente")))
INTENTS = {
    "extended": "an extended/club re-arrangement: longer than the source, "
                "with intro bed, body, breakdown and return",
    "radio": "a short radio edit: directly to the strongest material, "
             "much shorter than the source, no wasted bars",
    "ambient": "a subtractive ambient re-hearing: few stems at a time, "
               "textural and quiet, unlike the original energy",
}
RATING_RE = re.compile(r"(ARRANGEMENT_FIT|STRUCTURE|TRANSITIONS|ENERGY_ARC|OVERALL):\s*(\d+)\s*/\s*10")


def load_arrangements(ws):
    spec = importlib.util.spec_from_file_location("cand_arrangements", ws / "arrangements.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, "ARRANGEMENTS")


def render_clips(scores):
    clips = []
    n = 0
    for track, models in sorted(scores["runs"].items()):
        grid = json.loads((BENCH / "prep" / f"{track}.grid.json").read_text())
        for model, rec in sorted(models.items()):
            ws = BENCH / "runs" / model / track
            if not (ws / "arrangements.py").exists():
                continue
            try:
                arr = load_arrangements(ws)
            except Exception:
                continue
            clip_dir = ws / "oyente_clips"
            clip_dir.mkdir(exist_ok=True)
            for variation in INTENTS:
                if not rec["variations"].get(variation, {}).get("valid"):
                    continue
                n += 1
                neutral = f"clip-{n:03d}.mp3"
                dest = clip_dir / neutral
                if not dest.exists():
                    sa.render_variation(
                        str(ws / "stems"), grid["bpm_snapped"], arr[variation],
                        str(clip_dir / f"{neutral[:-4]}.wav"), preview=True)
                    (clip_dir / f"{neutral[:-4]}.wav").unlink(missing_ok=True)
                # Auralis converts excerpted (>range) audio to 48kHz stereo
                # 16-bit WAV: >~109s busts its 20 MiB cap. Pre-trim to 100s
                # MP3 ourselves so the file is sent unchanged (no conversion).
                import subprocess as _sp

                probe = _sp.run(["ffprobe", "-v", "error", "-show_entries",
                                 "format=duration", "-of", "csv=p=0", str(dest)],
                                capture_output=True, text=True)
                dur = float(probe.stdout.strip() or 0)
                if dur > 100:
                    tmp = dest.with_suffix(".tmp.mp3")
                    _sp.run(["ffmpeg", "-v", "error", "-y", "-i", str(dest),
                             "-t", "100", "-c:a", "libmp3lame", "-q:a", "4",
                             str(tmp)], check=True)
                    tmp.replace(dest)
                clips.append({"clip": neutral, "path": str(dest),
                              "model": model, "track": track,
                              "variation": variation})
    return clips


def judge_one(env, judge, clip, rubric_template):
    prompt = rubric_template.format(variation_intent=INTENTS[clip["variation"]])
    cmd = ["npm", "run", "-s", "oyente", "--", "run",
           "--audio", clip["path"], "--start", "0", "--end", "120",
           "--models", judge, "--prompt", prompt,
           "--temperature", "0.2", "--yes", "--json"]
    r = subprocess.run(cmd, cwd=AURALIS, env=env, capture_output=True, text=True, timeout=600)
    if r.returncode not in (0, 2):
        raise RuntimeError(f"auralis exit {r.returncode}: {r.stderr[-500:]}")
    return json.loads(r.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", required=True, help="audio-capable provider/model:free id, not a contestant")
    ap.add_argument("--limit", type=int, help="only judge first N clips (pilot)")
    args = ap.parse_args()
    if not re.fullmatch(r"[\w.-]+/[\w.:-]+:free", args.judge):
        raise SystemExit("judge must be an explicit :free model id")

    scores = json.loads((BENCH / "scores" / "scores.json").read_text())
    clips = render_clips(scores)
    (BENCH / "scores" / "oyente_map.json").write_text(json.dumps(clips, indent=2))
    if args.limit:
        clips = clips[:args.limit]
    print(f"{len(clips)} clips to judge with {args.judge}")

    env = dict(os.environ)
    env["OPENROUTER_API_KEY"] = load_key()
    env["AURALIS_DATABASE_URL"] = f"file:{BENCH / 'scores' / 'oyente.db'}"
    env.pop("AURALIS_MOCK_MODE", None)
    subprocess.run(["npm", "run", "db:migrate"], cwd=AURALIS, env=env,
                   capture_output=True, text=True, check=True)

    rubric = (BENCH / "prompt" / "OYENTE_RUBRIC.md").read_text()
    # resume: keep clips already judged with parseable ratings
    existing = {}
    prev = BENCH / "scores" / "oyente.json"
    if prev.exists():
        for v in json.loads(prev.read_text()):
            if v.get("ratings"):
                existing[v["clip"]] = v
    verdicts = []
    for clip in clips:
        if clip["clip"] in existing:
            verdicts.append(existing[clip["clip"]])
            print(f"{clip['clip']} (cached) ratings={existing[clip['clip']]['ratings']}", flush=True)
            continue
        res = judge_one(env, args.judge, clip, rubric)
        text = json.dumps(res)
        ratings = {k: int(v) for k, v in RATING_RE.findall(text)}
        verdicts.append({**clip, "ratings": ratings, "raw": res})
        print(f"{clip['clip']} {clip['variation']:8s} ratings={ratings}", flush=True)
        (BENCH / "scores" / "oyente.json").write_text(json.dumps(verdicts, indent=2))
    print(f"wrote {BENCH / 'scores' / 'oyente.json'}")


if __name__ == "__main__":
    main()
