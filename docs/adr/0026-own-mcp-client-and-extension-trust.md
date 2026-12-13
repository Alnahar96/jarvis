# ADR 0026 - Own minimal MCP client; extensions are untrusted programs (0.7.0)

## Status
Accepted (0.7.0).

## Context
The specification asks for MCP clients, configurable MCP servers and plugins that cannot bypass the permission
system or Private mode. The official Python SDK (`mcp` 2.x) is asynchronous and brings about 20 packages
(pywin32, OpenTelemetry, JWT/crypto, an SSE server). JARVIS needs three calls (initialize, tools/list,
tools/call) and must be able to kill a server immediately on STOP. Light mode should stay small.

## Decision
- A synchronous, stdlib-only client (`app/extensions/mcp_client.py`) for stdio and Streamable HTTP, protocol
  2025-06-18 (2025-03-26 and 2024-11-05 accepted). JARVIS declares no client capabilities.
- Interoperability is tested against a server built with the official SDK in a separate virtual environment
  (`JARVIS_TEST_MCP_PYTHON`, also in CI), so the SDK never becomes a runtime dependency.
- Plugins are MCP servers with a manifest. There is no in-process plugin API: third-party code never runs inside
  the JARVIS process.
- Third-party tools are reached through one tool (`external_tool`) that passes the central policy; the owner
  reviews each tool, changes invalidate the review, results are untrusted data.
- Private mode: no MCP process runs unless it is inside a real network sandbox (Linux namespaces). Without such a
  sandbox (Windows) MCP servers and plugins are not started in Private mode at all.

## Consequences
- No claim that JARVIS can contain a malicious plugin's file access: documented in EXTENSIONS.md and shown in the
  dashboard.
- Features of MCP beyond tools (resources, prompts, sampling, elicitation) are not available.
- The client follows the specification, not the SDK's behaviour; differences would show in the interop test.
