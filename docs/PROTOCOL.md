# MCP 1.0 + 2.0 in one server

"支持 MCP 1.0、2.0" is implemented as **both protocol eras on one endpoint**,
detected per request — not as an SDK version pin.

| | MCP 1.0 (legacy) | MCP 2.0 (modern) |
|---|---|---|
| Revisions | 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25 | 2026-07-28 |
| Handshake | `initialize` + `notifications/initialized` | none; `server/discover` |
| State | `Mcp-Session-Id` over HTTP | stateless; explicit `capture_id` handles |
| Per-request meta | — | `_meta` protocolVersion + clientCapabilities (+clientInfo) |
| HTTP headers | session id | `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name` |
| Results | plain | `resultType:"complete"`, cacheable `ttlMs`/`cacheScope`, serverInfo in `_meta` |
| Tool output | text; `structuredContent` from 2025-06-18 | text + `structuredContent` |
| Subscriptions | GET SSE stream | `subscriptions/listen` (static lists here) |

Errors: unsupported modern version → `-32022` with the supported list;
HTTP header/`_meta` mismatch → `-32020`; tool failures are tool results with
`isError:true` and a structured `{error:{code,message,hint}}` payload, so
agents can self-repair (e.g. run `doctor`, install the extension, pass a
`window_id`).

## Examples

Legacy (stdio):

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"my-client","version":"1.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"frame_overview","arguments":{"capture_id":"cap-1"}}}
```

Modern (stdio or HTTP POST /mcp, no handshake):

```json
{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"frame_overview","arguments":{"capture_id":"cap-1"},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
```

Why stateless works here: capture state lives behind explicit handles in the
router, not in a protocol session, so any request can land on any connection
and two captures can be diffed across backends. The one piece of server-side
state is the open-capture table itself, which is the product, not transport.
