# AGENTS.md — working on renderdoc-mcp-ultimate

Instructions for AI coding agents (and humans) contributing to this repo.
`CLAUDE.md` points here; this file is the single source of truth.

## What this is

An MCP server for RenderDoc frame debugging: MCP 1.0 legacy revisions
(2024-11-05 … 2025-11-25) and MCP 2.0 stateless revision (2026-07-28) from
one endpoint, headless replay + live qrenderdoc bridge + renderdoccmd,
55 tools in core/full/expert profiles, zero runtime dependencies.
Design rationale: `docs/DESIGN.md`. Prior-art audit: `docs/AUDIT.md`.
Coverage/verification ledger: `docs/COVERAGE.md`.

## Commands

```bash
PYTHONPATH=src python3 -m unittest discover -s tests   # full test suite (mock backend)
PYTHONPATH=src python3 -m renderdoc_mcp_ultimate demo  # synthetic end-to-end
PYTHONPATH=src python3 -m renderdoc_mcp_ultimate doctor
PYTHONPATH=src python3 -m renderdoc_mcp_ultimate tools --profile expert
pip install .                                          # console script: renderdoc-mcp-ultimate
```

No RenderDoc/GPU is needed for tests: the mock backend is synthetic and
labelled `evidence: "synthetic"`. Never present mock results as real replay.

## Layout

```
src/renderdoc_mcp_ultimate/
  cli.py transports.py mcp_protocol.py tool_registry.py backend_router.py install_discovery.py diagnostics.py
  renderdoc_ops.py jsonable.py headless_worker.py     # Python 3.8-compatible (see below)
  backends/  headless.py live_bridge.py renderdoccmd.py synthetic.py
  extension/renderdoc_mcp_ultimate_bridge/ # packaged copy of the qrenderdoc extension
extension/renderdoc_mcp_ultimate_bridge/   # repo-visible copy (must not drift)
docs/  AUDIT DESIGN PROTOCOL TOOLS COVERAGE
tests/ unittest, stdlib only
skills/renderdoc-ultimate/SKILL.md         # agent workflow skill
```

## Hard rules

1. **Zero runtime dependencies.** Standard library only, Python ≥ 3.10 for
   the server. Do not add an MCP SDK; the wire protocol is implemented in
   `mcp_protocol.py` on purpose (SDKs pin one protocol era).
2. **`renderdoc_ops.py`, `jsonable.py`, `headless_worker.py` and the extension
   `__init__.py` must stay Python 3.8-compatible** — they run inside
   RenderDoc's bundled interpreter (3.8 in v1.46+) and are copied verbatim
   into the qrenderdoc extension. No `match`, no `X | Y` annotations, no
   walrus-in-comprehension tricks that break 3.8 parsing. A test parses them
   with `feature_version=(3, 8)`.
3. **Extension copies must not drift.** `extension/...` and
   `src/renderdoc_mcp_ultimate/extension/...` are byte-identical;
   `test_extension_copies_do_not_drift` enforces it. Edit both.
4. **Evidence labels are product surface.** Every tool result carries
   `evidence: measured|derived|estimated|heuristic|synthetic`. Heuristics
   must say so; never upgrade a guess to measured.
5. **Summary-first, bounded payloads.** Lists paginate (`limit`/`offset`),
   bytes/text cap with explicit truncation markers. Do not return unbounded
   dumps to the model.
6. **Safety defaults stay.** HTTP loopback + Origin check + optional token;
   bridge token file; `eval_python` needs expert profile AND `--enable-eval`;
   write/destructive tools carry MCP annotations; `RENDERDOC_MCP_ROOTS`
   path confinement must keep working.
7. **Original code only.** Mechanisms may be distilled from prior art
   (see `NOTICE.md`); do not copy third-party source, especially from
   projects without a license (Linkingooo, JinxiangW — ideas only).
   Do not bundle RenderDoc binaries.
8. **Honest verification.** `docs/COVERAGE.md` distinguishes implemented /
   verified / UNVERIFIED. If you did not run it against a real RenderDoc
   capture, it is UNVERIFIED — say so in the PR and the ledger.

## Adding a tool

1. Implement the op in `renderdoc_ops.py` (real backend) **and** `backends/synthetic.py`
   (synthetic), or as a composite handler in `tool_registry.py` over existing ops.
2. Register in `tool_registry.py` with profile, schema, read-only/destructive hints.
   Core profile is a context budget — new tools default to `full`.
3. Regenerate `docs/TOOLS.md` from the registry (script in git history /
   ask the registry; do not hand-edit counts).
4. Add a mock end-to-end test; update `docs/COVERAGE.md` and `CHANGELOG.md`.
5. Tool counts in README/CHANGELOG must match the registry
   (core 31 / full 66 / expert 68; version stays 1.5.0 until the user bumps it).

## Protocol changes

Both eras must keep working: legacy `initialize` negotiation (counter-offer
2025-11-25 for modern versions), modern `server/discover` + per-request
`_meta`, `-32022` unsupported version, `-32020` header mismatch,
`resultType`/`ttlMs`/`cacheScope` on modern results, `structuredContent`
only from 2025-06-18. Tests in `tests/test_protocol.py` and
`tests/test_http_cli.py` pin this behaviour — extend, don't weaken.

## Commits and releases

- One logical change per commit; message says what and why.
- Version lives in `pyproject.toml` and `src/.../__init__.py` — bump both,
  add a `CHANGELOG.md` entry.
- `.github/workflows/ci.yml` runs tests on Linux/Windows/macOS × py3.10/3.12
  with the mock backend (no RenderDoc on runners).
