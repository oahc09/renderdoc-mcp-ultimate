# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md) — it is the single source of truth
for this repository (layout, commands, hard rules, how to add tools,
protocol invariants, verification honesty).

Quick reminders:

- Tests: `PYTHONPATH=src python3 -m unittest discover -s tests`
  (mock backend, no RenderDoc needed; results are `evidence: "synthetic"`).
- Zero runtime dependencies; do not add an MCP SDK.
- `renderdoc_ops.py` / `jsonable.py` / `headless_worker.py` / extension stay
  Python 3.8-compatible; the two extension copies must not drift.
- Evidence labels (`measured|derived|estimated|heuristic|synthetic`) are
  product surface — never present a heuristic or mock result as measured.
- Real RenderDoc replay status lives in `docs/COVERAGE.md`; if you didn't
  run it on a real capture, it's UNVERIFIED.
