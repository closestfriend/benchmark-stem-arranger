#!/usr/bin/env python3
"""Tag stems by musical role: DSP profiler + LAION-CLAP zero-shot.

For every stem in every test track:
  - DSP: silence %, RMS, first/last active second;
  - excerpts: up to 3 deterministic 10 s windows (loudest, first-active,
    mid-active) at CLAP's native 48 kHz;
  - CLAP (laion/clap-htsat-fused) cosine vs multi-phrase role prompts,
    averaged over excerpts, with margin + excerpt agreement;
  - tier: high (margin>=0.05 and all excerpts agree) / medium (margin>=0.02
    or >=2 excerpts agree) / low / unknown (silent stems).
    These thresholds are PROVISIONAL (unpublished for music-role prompts);
    calibrate on filename-hinted stems before trusting tiers — see README.

Writes ../prep/<track>.tags.json per track. Deterministic given the model
weights: same excerpts, same prompts, CPU inference.
"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

BENCH = Path(__file__).resolve().parent.parent
TRACKS = Path(os.environ.get("STEM_DIR", str(BENCH.parent / "stems")))
PREP = BENCH / "prep"
MODEL_ID = "laion/clap-htsat-fused"

ROLES = {
    "drums_full": ["a full drum kit groove", "drums playing a beat"],
    "kick": ["a kick drum pattern", "kick drum hits"],
    "snare_clap": ["snare drum and clap hits", "a snare backbeat"],
    "hats_perc": ["hi-hats and percussion", "shaker and cymbals"],
    "bass_808_sub": ["an 808 bass line", "sub bass synthesizer"],
    "synth_pad": ["a sustained synthesizer pad", "ambient synth chords"],
    "synth_lead_arp": ["a synth lead melody", "an arpeggiated synthesizer"],
    "keys_piano": ["piano playing", "electric piano chords"],
    "guitar": ["an electric guitar", "guitar arpeggio"],
    "vox_vocal": ["singing vocals", "a vocal performance"],
    "vox_chop": ["chopped vocal samples", "vocal chops in a beat"],
    "fx_riser_impact": ["a riser, impact or explosion effect", "a sound effect sweep"],
    "loop_texture": ["a music loop or sample texture", "background musical texture"],
    "noise_silence": ["silence", "static noise"],
}


def stem_key(filename_stem):
    import re

    return re.sub(r"[^a-z0-9]+", "_", filename_stem.lower()).strip("_") or "_"


def pick_excerpts(mono, sr, win_s=10.0, hop_s=5.0):
    win, hop = int(win_s * sr), int(hop_s * sr)
    if len(mono) <= win:
        return [mono]
    starts = list(range(0, len(mono) - win + 1, hop))
    rms = [float(np.sqrt(np.mean(mono[s:s + win] ** 2) + 1e-12)) for s in starts]
    loudest = starts[int(np.argmax(rms))]
    active = [s for s, r in zip(starts, rms) if r > 10 ** (-50 / 20)]
    picks = [loudest]
    if active:
        if active[0] not in picks:
            picks.append(active[0])
        mid = active[len(active) // 2]
        if mid not in picks:
            picks.append(mid)
    return [mono[s:s + win] for s in picks]


def dsp_profile(mono, sr):
    frame = int(0.1 * sr)
    n = len(mono) // frame
    rms = np.sqrt(np.mean(mono[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-12)
    active = db > -60
    first = float(np.argmax(active) * 0.1) if active.any() else None
    last = float((n - 1 - np.argmax(active[::-1])) * 0.1) if active.any() else None
    return {
        "silence_pct": round(float(1 - active.mean()), 3),
        "rms_dbfs": round(float(20 * np.log10(np.sqrt(np.mean(mono ** 2)) + 1e-12)), 1),
        "first_active_s": first, "last_active_s": last,
    }


def main():
    only = sys.argv[1:] or None
    import torch
    from transformers import AutoModel, AutoProcessor

    print(f"loading {MODEL_ID} ...")
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModel.from_pretrained(MODEL_ID)
    model.eval()

    # text embeddings per role (phrase-averaged, L2-normalized)
    role_emb = {}
    with torch.no_grad():
        for role, phrases in ROLES.items():
            inputs = processor(text=phrases, return_tensors="pt", padding=True)
            emb = model.get_text_features(**inputs)
            if hasattr(emb, "pooler_output"):  # transformers>=5: normalized embeds here
                emb = emb.pooler_output
            emb = emb / emb.norm(dim=-1, keepdim=True)
            mean = emb.mean(dim=0)
            role_emb[role] = (mean / mean.norm()).numpy()

    for track_dir in sorted(p for p in TRACKS.iterdir() if p.is_dir()):
        if only and track_dir.name not in only:
            continue
        slug = track_dir.name.lower().replace(" ", "-")
        stems = []
        for wav in sorted(track_dir.glob("*.wav")):
            audio, sr = sf.read(wav, dtype="float32", always_2d=True)
            mono = audio.mean(axis=1)
            dsp = dsp_profile(mono, sr)
            excerpts = pick_excerpts(mono, sr)
            per_excerpt_top = []
            cos_by_role = {r: [] for r in ROLES}
            with torch.no_grad():
                for ex in excerpts:
                    # 1-D audio only: a leading batch dim makes the v5
                    # feature extractor explode (observed OOM/hang).
                    inputs = processor(
                        audio=np.asarray(ex, dtype="float32"),
                        sampling_rate=sr, return_tensors="pt",
                    )
                    emb = model.get_audio_features(**inputs)
                    if hasattr(emb, "pooler_output"):
                        emb = emb.pooler_output
                    emb = (emb / emb.norm(dim=-1, keepdim=True)).numpy()[0]
                    scores = {r: float(emb @ e) for r, e in role_emb.items()}
                    per_excerpt_top.append(max(scores, key=scores.get))
                    for r, s in scores.items():
                        cos_by_role[r].append(s)
            agg = {r: round(float(np.mean(v)), 4) for r, v in cos_by_role.items()}
            ranked = sorted(agg.items(), key=lambda kv: -kv[1])
            margin = round(ranked[0][1] - ranked[1][1], 4)
            agree = sum(1 for t in per_excerpt_top if t == ranked[0][0])
            if dsp["silence_pct"] > 0.95:
                tier, top_role = "unknown", "noise_silence"
            elif margin >= 0.05 and agree == len(excerpts):
                tier, top_role = "high", ranked[0][0]
            elif margin >= 0.02 or agree >= max(2, len(excerpts) - 1):
                tier, top_role = "medium", ranked[0][0]
            else:
                tier, top_role = "low", ranked[0][0]
            rec = {
                "stem_key": stem_key(wav.stem),
                "filename": wav.name,
                **dsp,
                "role_top": top_role,
                "role_scores": dict(ranked),
                "margin": margin,
                "excerpt_agreement": f"{agree}/{len(excerpts)}",
                "tier": tier,
            }
            stems.append(rec)
            print(f"  {wav.name[:52]:52s} {top_role:16s} tier={tier:7s} "
                  f"margin={margin:.3f} silence={dsp['silence_pct']:.0%}")
        dest = PREP / f"{slug}.tags.json"
        dest.write_text(json.dumps(
            {"track_dir": track_dir.name, "model": MODEL_ID,
             "thresholds_provisional": True, "stems": stems}, indent=2))
        print(f"== {track_dir.name} -> {dest.name}")


if __name__ == "__main__":
    main()
