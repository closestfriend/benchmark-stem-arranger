# Task: arrange "{track_title}"

Track directory: `{track_dir}` · Source stems: {n_stems} WAVs in `stems/`
Duration: {duration_s:.1f}s at {sr} Hz · Grid: {bpm_snapped} BPM \
({beats_per_bar}/4), bar 1 at {grid_offset_sec:.3f}s, {total_bars} bars total \
(grid confidence: `{grid_confidence}`, fitted BPM {bpm_fitted:.2f})

Read `AGENTS.md` in this workspace first — it contains the full toolkit
contract, and everything below assumes it. In short:

1. Confirm stem keys with `python3 stem_arranger.py --folder stems --list`.
2. Read `tags.json` for per-stem role tags, tiers, and activity ranges.
3. Write all three variations (`extended`, `radio`, `ambient`) into
   `arrangements.py`, using only the supplied BPM and bars `1..{total_bars}`.
4. Render with `--preview`, fix all errors/clamp warnings, and check the
   printed durations against your bar totals.
5. Finish with `NOTES.md` explaining the musical intent of every section
   in every variation, and render one final time so `renders/` matches
   the final `arrangements.py` exactly.

When you are done, reply with a short summary of the three arrangements.
Do not modify anything outside this workspace.
