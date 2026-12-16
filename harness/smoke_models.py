#!/usr/bin/env python3
"""Smoke-test candidate free models for real tool-calling.

One tiny OpenRouter call per candidate: the model must emit a function call
to `read_file` for grid.json. A model that answers in prose, errors, or
times out fails the smoke test and is not eligible as a contestant
(benchmark requires tool use; see README). Results -> ../scores/model_smoke.json
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from agent_loop import load_key, api_call, TOOL_DEFS  # noqa: E402

CANDIDATES = [
    "meta/muse-ember-1.1:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "recursive/flint-v1.1:free",
    "~recursive/flint-latest:free",
    "liquid/lfm-3-1.7b:free",
    "scaledown/toolcall:free",
]


def main():
    key = load_key()
    out = []
    for mid in CANDIDATES:
        events = []
        t0 = time.monotonic()
        try:
            resp = api_call(
                key, mid,
                [{"role": "user",
                  "content": "Read the file grid.json now using the read_file tool "
                             "and tell me its bpm_snapped value."}],
                {"temperature": 0.0, "max_tokens": 512, "timeout_s": 180},
                lambda ev: events.append(ev),
            )
            msg = ((resp.get("choices") or [{}])[0].get("message") or {})
            tcs = msg.get("tool_calls") or []
            names = [(tc.get("function") or {}).get("name") for tc in tcs]
            passed = "read_file" in names
            rec = {"model": mid, "pass": passed, "tool_calls": names,
                   "model_returned": resp.get("model"),
                   "content_prefix": (msg.get("content") or "")[:200],
                   "usage": resp.get("usage"),
                   "elapsed_s": round(time.monotonic() - t0, 1),
                   "error": resp.get("error")}
        except Exception as e:
            rec = {"model": mid, "pass": False, "tool_calls": [],
                   "elapsed_s": round(time.monotonic() - t0, 1),
                   "error": str(e)[:400], "events": events}
        out.append(rec)
        print(f"{'PASS' if rec['pass'] else 'FAIL'}  {mid}  "
              f"({rec['elapsed_s']}s) tools={rec['tool_calls']} "
              f"err={str(rec.get('error'))[:120]}", flush=True)

    dest = Path(__file__).parent.parent / "scores" / "model_smoke.json"
    dest.write_text(json.dumps(out, indent=2))
    print(f"\nwrote {dest}")


if __name__ == "__main__":
    main()
