# Notice and attribution

`renderdoc-mcp-ultimate` is an original implementation. No third-party source
code was copied. Its design distills mechanisms observed in these open-source
projects (audited 2026-12-19; see `docs/AUDIT.md` for the full comparison):

| Project | License | Mechanism distilled |
|---|---|---|
| halby24/RenderDocMCP | MIT | qrenderdoc extension + file-IPC fallback, service split |
| jiaboli-github/renderdoc-mcp | MIT | widest structured surface, diff, CI assertions, shader edit, CLI twin |
| Linkingooo/renderdoc-mcp | *none found — ideas only* | one-call diagnostics, prompts, human-readable enums |
| Hengle/RenderDocMCP2 | MIT | texture-purpose/lighting heuristics (evidence-labelled here), three-layer split |
| JinxiangW/renderdoc-mcp | *none found — ideas only* | summary-first/token economy, reverse lookup, multi-window live bridge |
| Azuredusk026/renderdoc-mcp-analyzer | MIT | async/batch analysis, cache, HTML report, VRAM audit |
| KallkaGo/RenderDocMCPFusion | MIT | explicit capture handles, provenance/capability manifest, print-config onboarding |
| EdenLabs/agentic-renderdoc | MIT | live API introspection, texture-as-image, radical simplicity (eval gated here) |
| SleepEaaarly/RenderDocMCP | MIT | all-API buffer retrieval, remote-device replay direction |
| Straw1997/renderdocBread | MIT (RenderDoc fork) | frame flow graph, CBuffer live edit, shader intermediate visualization (v1.1.0) |
| scarletfantasy/renderdoc-mcp | (see repo) | event dossier, analysis worklist, texture region probe, investigation workspace (v1.3.0) |

RenderDoc itself (https://github.com/baldurk/renderdoc) is MIT-licensed,
© Baldur Karlsson and contributors. This project does not bundle RenderDoc
binaries and is not affiliated with or endorsed by the RenderDoc project.
The Model Context Protocol is an open standard; protocol behaviour here is
implemented from the published specification revisions.
