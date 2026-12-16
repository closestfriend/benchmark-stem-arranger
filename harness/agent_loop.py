#!/usr/bin/env python3
"""Long-form stem-arranger benchmark: one free OpenRouter model, one track.

Design contract (see ../README.md):
- The model gets an identical workspace per (model, track): AGENTS.md
  (prompt/SYSTEM.md), TASK.md (rendered prompt/TASK.md), grid.json,
  tags.json, a copy of stem_arranger.py, a template arrangements.py, and
  stems/ as symlinks to the source WAVs (read-only by tool policy).
- The model acts only through four tools: list_dir, read_file, write_file,
  run_command. run_command executes inside the workspace with the
  benchmark venv first on PATH (`python3` = venv python), a timeout, and
  a small blocklist (no absolute paths outside the workspace, no network
  tools, no writes into stems/).
- Everything is logged to transcript.jsonl (messages, tool calls, results,
  usage, timing). Cost is asserted zero when OpenRouter reports cost.
- Temperature/seed are fixed in models.json so runs are comparable; the
  creative choices themselves are intentionally stochastic (that variance
  across models is part of what the benchmark measures — see README).

Auth: OPENROUTER_API_KEY env, else OpenCode's auth.json (same lookup as
the openrouter-free-delegate skill's free_worker.py). Key is never printed.
Only explicit `provider/model:free` IDs are accepted.
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
SOURCE_TRACKS = Path(os.environ.get("STEM_DIR", str(BENCH.parent / "stems")))
TOOLKIT = Path(os.environ.get("STEM_ARRANGER_DIR", str(BENCH.parent / "stem-arranger"))) / "stem_arranger.py"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List entries of a directory inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 text file inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a text file inside the workspace (overwrites). "
            "Not allowed under stems/. Intended for arrangements.py and NOTES.md.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command inside the workspace "
            "(cwd = workspace root, 180s timeout). `python3` is the benchmark "
            "venv python with soundfile/numpy. Intended for rendering with "
            "stem_arranger.py and small read-only checks.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
]

BLOCKLIST = [
    r"\bcurl\b", r"\bwget\b", r"\bsudo\b", r"\brm\s+-[rf]", r"\bmkfs\b",
    r"/Users/", r"/Volumes/", r"/etc/", r"OPENROUTER|api[_-]?key",
    r">\s*stems/", r"\|\s*tee\s+stems/", r"\bchmod\b.*stems",
]
MAX_TOOL_OUTPUT = 12000


def load_key():
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    for path in (data / "opencode/auth.json", config / "opencode/auth.json"):
        try:
            auth = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise ValueError("Could not read OpenCode authentication.") from None
        entry = auth.get("openrouter") or auth.get("https://openrouter.ai")
        if isinstance(entry, dict):
            k = entry.get("key") or entry.get("apiKey")
            if isinstance(k, str) and k.strip():
                return k.strip()
    raise ValueError("No OpenRouter API key found.")


def slugify(s):
    # Must match prep_grid.py/prep_tags.py naming: spaces -> '-', keep dots
    # ("track c" -> "track-c"). Model ids use a stricter slug below.
    return s.strip().lower().replace(" ", "-")


def slugify_model(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def resolve_inside(workspace, path):
    p = (workspace / path).resolve()
    if workspace.resolve() not in p.parents and p != workspace.resolve():
        raise ValueError(f"path escapes workspace: {path}")
    return p


def build_workspace(model_id, track_dir_name, prep, force=False):
    model_slug = slugify_model(model_id.replace(":free", ""))
    track_slug = slugify(track_dir_name)
    ws = BENCH / "runs" / model_slug / track_slug
    if ws.exists() and not force:
        raise ValueError(f"workspace exists (use --force to rebuild): {ws}")
    if ws.exists():
        shutil.rmtree(ws)
    (ws / "stems").mkdir(parents=True)

    src = SOURCE_TRACKS / track_dir_name
    wavs = sorted(src.glob("*.wav"))
    if not wavs:
        raise ValueError(f"no wav stems in {src}")
    for w in wavs:
        (ws / "stems" / w.name).symlink_to(w.resolve())

    shutil.copy2(TOOLKIT, ws / "stem_arranger.py")
    (ws / "AGENTS.md").write_text((BENCH / "prompt" / "SYSTEM.md").read_text())
    shutil.copy2(BENCH / "prep" / f"{track_slug}.grid.json", ws / "grid.json")
    shutil.copy2(BENCH / "prep" / f"{track_slug}.tags.json", ws / "tags.json")

    (ws / "arrangements.py").write_text(
        '"""Arrangement variations — fill in all three (see AGENTS.md).\n\n'
        "Stem keys are the `stem_key` values in tags.json. Bars are\n"
        "1-indexed inclusive and must stay within grid.json total_bars.\n"
        '"""\n\nARRANGEMENTS = {\n    "extended": [],\n    "radio": [],\n    "ambient": [],\n}\n'
    )
    task = (BENCH / "prompt" / "TASK.md").read_text()
    rendered = task.format(
        track_title=track_dir_name,
        track_dir=track_dir_name,
        n_stems=len(wavs),
        duration_s=prep["duration_s"],
        sr=prep["sr"],
        bpm_snapped=prep["bpm_snapped"],
        bpm_fitted=prep["bpm_fitted"],
        beats_per_bar=prep.get("beats_per_bar", 4),
        grid_offset_sec=prep.get("grid_offset_sec", 0.0),
        total_bars=prep["total_bars"],
        grid_confidence=prep.get("grid_confidence", "unknown"),
    )
    (ws / "TASK.md").write_text(rendered)
    return ws


def completion_missing(ws):
    """Artefacts required before a no-tool-call reply counts as finished."""
    missing = []
    arr_path = ws / "arrangements.py"
    ok = False
    if arr_path.exists():
        try:
            import importlib.util

            spec = importlib.util.spec_from_file_location("cand_arr", arr_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            arr = getattr(mod, "ARRANGEMENTS", {})
            ok = all(arr.get(k) for k in ("extended", "radio", "ambient"))
        except Exception:
            ok = False
    if not ok:
        missing.append("arrangements.py does not yet define non-empty extended/radio/ambient")
    for v in ("extended", "radio", "ambient"):
        if not (ws / "renders" / f"{v}.wav").exists():
            missing.append(f"renders/{v}.wav not rendered")
    if not (ws / "NOTES.md").exists():
        missing.append("NOTES.md not written")
    return missing


def execute_tool(workspace, name, args):
    import subprocess

    try:
        if name == "list_dir":
            p = resolve_inside(workspace, args.get("path", "."))
            lines = []
            for e in sorted(p.iterdir()):
                kind = "dir" if e.is_dir() else "file"
                link = f" -> {os.readlink(e)}" if e.is_symlink() else ""
                lines.append(f"{kind}  {e.name}{link}")
            return "\n".join(lines) or "(empty)"
        if name == "read_file":
            p = resolve_inside(workspace, args["path"])
            if p.is_dir():
                return "error: path is a directory; use list_dir"
            text = p.read_text(errors="replace")
            return text[:MAX_TOOL_OUTPUT] + (
                "\n...[truncated]" if len(text) > MAX_TOOL_OUTPUT else ""
            )
        if name == "write_file":
            rel = args["path"]
            if rel.replace("\\", "/").startswith("stems/") or "/stems/" in rel:
                return "error: writes under stems/ are forbidden"
            p = resolve_inside(workspace, rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(args["content"])
            return f"wrote {rel} ({len(args['content'])} chars)"
        if name == "run_command":
            cmd = args["command"]
            for pat in BLOCKLIST:
                if re.search(pat, cmd):
                    return f"error: command blocked by policy (matched {pat!r})"
            env = dict(os.environ)
            # venv lives on local disk (UV_PROJECT_ENVIRONMENT) because the
            # benchmark folder is on an SMB volume where venv installs crawl;
            # fall back to a project-local .venv if that's what exists.
            cands = [os.environ.get("BENCH_VENV"),
                     str(Path.home() / ".local/share/stem-benchmark-venv"),
                     str(BENCH / ".venv")]
            venv_bin = next((str(Path(c) / "bin") for c in cands
                             if c and (Path(c) / "bin" / "python3").exists()),
                            str(BENCH / ".venv" / "bin"))
            env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
            r = subprocess.run(
                cmd, shell=True, cwd=workspace, env=env,
                capture_output=True, text=True, timeout=180,
            )
            out = (r.stdout + r.stderr)[:MAX_TOOL_OUTPUT]
            return f"exit {r.returncode}\n{out}"
        return f"error: unknown tool {name}"
    except Exception as e:  # tool errors go back to the model, not the harness
        return f"error: {type(e).__name__}: {e}"


def api_call(key, model_id, messages, cfg, log):
    payload = {
        "model": model_id,
        "messages": messages,
        "tools": TOOL_DEFS,
        "tool_choice": "auto",
        "temperature": cfg.get("temperature", 0.7),
        "max_tokens": cfg.get("max_tokens", 4096),
        "provider": {
            "max_price": {"prompt": 0, "completion": 0},
            "require_parameters": cfg.get("require_parameters", True),
        },
    }
    if cfg.get("seed") is not None:
        payload["seed"] = cfg["seed"]
    data = json.dumps(payload).encode()
    last_err = None
    for attempt in range(3):
        req = urllib.request.Request(
            ENDPOINT, data=data,
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=cfg.get("timeout_s", 600)) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            body = e.read()[:500].decode("utf-8", "replace")
            e.close()
            last_err = f"HTTP {e.code}: {body}"
            log({"type": "http_error", "attempt": attempt, "error": last_err})
            if e.code in (400, 401, 403, 404):
                raise RuntimeError(last_err) from None
            time.sleep([10, 30][min(attempt, 1)])
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            log({"type": "http_error", "attempt": attempt, "error": last_err})
            time.sleep([10, 30][min(attempt, 1)])
    raise RuntimeError(f"API failed after retries: {last_err}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="explicit provider/model:free id")
    ap.add_argument("--track", required=True, help="track dir name under $STEM_DIR")
    ap.add_argument("--models-file", default=str(BENCH / "models.json"))
    ap.add_argument("--max-turns", type=int, default=30)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="build workspace, print task, no API calls")
    args = ap.parse_args()

    if not re.fullmatch(r"[\w.-]+/[\w.:-]+:free", args.model):
        raise SystemExit("only explicit provider/model:free ids are allowed")
    models_cfg = json.loads(Path(args.models_file).read_text())
    defaults = {k: v for k, v in models_cfg.items() if k not in ("models", "judge")}
    cfg = {**defaults,
           **next((m for m in models_cfg["models"] if m["id"] == args.model), {})}
    if not cfg:
        raise SystemExit(f"{args.model} not in models.json")

    track_slug = slugify(args.track)
    prep = json.loads((BENCH / "prep" / f"{track_slug}.grid.json").read_text())
    ws = build_workspace(args.model, args.track, prep, force=args.force)
    log_path = ws / "transcript.jsonl"

    def log(ev):
        ev = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **ev}
        with log_path.open("a") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    log({"type": "run_start", "model": args.model, "track": args.track,
         "cfg": cfg, "workspace": str(ws)})
    if args.dry_run:
        print((ws / "TASK.md").read_text())
        print(f"\nworkspace: {ws}")
        return 0

    key = load_key()
    messages = [
        {"role": "system", "content": (BENCH / "prompt" / "SYSTEM.md").read_text()},
        {"role": "user", "content": (ws / "TASK.md").read_text()},
    ]
    started = time.monotonic()
    status = "max_turns"
    for turn in range(1, args.max_turns + 1):
        t0 = time.monotonic()
        resp = api_call(key, args.model, messages, cfg, log)
        if resp.get("error"):
            log({"type": "api_error", "turn": turn, "error": resp["error"]})
            status = "api_error"
            break
        usage = resp.get("usage") or {}
        cost = usage.get("cost")
        if cost is not None and float(cost) != 0:
            log({"type": "nonzero_cost", "turn": turn, "cost": cost})
            status = "nonzero_cost_abort"
            break
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        messages.append(msg)
        log({"type": "assistant", "turn": turn, "model_returned": resp.get("model"),
             "finish_reason": choice.get("finish_reason"),
             "content": msg.get("content"), "tool_calls": msg.get("tool_calls"),
             "usage": usage, "elapsed_s": round(time.monotonic() - t0, 1)})
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            # Completion gate: a bare stop (or a reasoning-length cutoff with
            # empty content) is not "done" unless the artefacts exist.
            # Reasoning models routinely burn max_tokens thinking and emit
            # finish_reason=length with no visible output; nudge and continue.
            missing = completion_missing(ws)
            if not missing and choice.get("finish_reason") != "length":
                status = "model_finished"
                break
            nudge = (
                "Continue working on the task. "
                + (f"Not complete yet: {missing}. " if missing else
                   "Your last reply was cut off (length limit). ")
                + "Write arrangements.py with all three variations now "
                  "(use write_file), render with stem_arranger.py --preview, "
                  "fix any errors or clamp warnings, then write NOTES.md. "
                  "Keep reasoning brief and act through tools."
            )
            log({"type": "nudge", "turn": turn, "missing": missing,
                 "finish_reason": choice.get("finish_reason")})
            messages.append({"role": "user", "content": nudge})
            continue
        for tc in tool_calls:
            fn = tc.get("function") or {}
            try:
                targs = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                targs = {}
            result = execute_tool(ws, fn.get("name", ""), targs)
            log({"type": "tool_result", "turn": turn, "id": tc.get("id"),
                 "name": fn.get("name"), "args": targs, "result": result[:MAX_TOOL_OUTPUT]})
            messages.append({"role": "tool", "tool_call_id": tc.get("id"),
                             "content": result})

    log({"type": "run_end", "status": status,
         "elapsed_s": round(time.monotonic() - started, 1)})
    print(f"{status}  model={args.model} track={args.track}")
    print(f"workspace: {ws}")
    print(f"transcript: {log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
