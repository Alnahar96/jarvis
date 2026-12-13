# MCP servers and plugins (0.7.0)

JARVIS can use tools of **MCP servers** (Model Context Protocol, protocol version 2025-06-18; stdio and Streamable
HTTP) and of **plugins** (MCP servers packaged with a `jarvis-plugin.json` manifest).

## Honest trust model

An MCP server or plugin is a program someone else wrote. JARVIS starts it as a separate process **with your normal
user rights**. A restriction inside JARVIS is not an operating-system security boundary, so JARVIS cannot make a
malicious program harmless (it could read your files by itself). What JARVIS does control:

| Protection | How |
|---|---|
| Off by default | nothing runs until you add a server / install a plugin, switch it on and approve its tools; agents cannot add, install or approve anything |
| Minimal environment | the process gets only `PATH`, system folders, temp, locale and the secrets you assigned to that server; no JARVIS settings, API keys, session or folder paths; its working folder is an empty folder under `data/external/<id>/work` |
| No shells | `cmd`, PowerShell, bash etc. are refused as server programs; arguments to `.cmd`/`.bat` programs may not contain `& | < > ^ % "` |
| Tool review | every tool must be approved; a tool whose name, description or input schema changes later is blocked until you approve it again (protection against "rug pulls") |
| Permission system | each call goes through `external_tool`: scope *Use tools of MCP servers and plugins* (default ask) and a confirmation with the server, the tool and the exact arguments - unless you exempt a single tool ("ask before each use" off) |
| Untrusted results | answers and tool descriptions are marked as third-party data; afterwards every action of the run needs your approval |
| Argument check | arguments are checked against the tool's input schema before they leave JARVIS (64 KB limit) |
| Server requests | JARVIS offers no sampling, roots or elicitation; such requests from a server are refused |
| STOP, timeouts, crashes | STOP kills all server processes and their children at once; a timeout or crash kills the server; the next approved call starts a fresh one |
| Private mode | servers that may use the network are not started and running ones are stopped. A local server can run in Private mode **only inside a network sandbox**: on Linux a user + network namespace (`unshare -rn`); **Windows has no such sandbox without administrator rights, so on Windows MCP servers and plugins do not run in Private mode at all**. Remote (HTTP) servers are blocked unless they are on this computer |
| Resources | the number of running servers follows the operating mode; idle servers are stopped (mode's idle-unload time) |
| Plugins | installed from a folder or zip into `data/plugins/<id>`; links, absolute paths and `..` are refused, size limits apply; file hashes are recorded and checked at every start: a modified plugin is switched off |

## Adding an MCP server
**Extensions -> Add MCP server**: id, name, program (full path or a name on PATH, e.g. `npx`), arguments (one per
line), network (*no network* uses the sandbox where available). Then switch it on, press **List tools**, read each
tool's description and approve the ones you want. Secrets for a server (environment variables) are declared in its
configuration and saved through the API (`POST /api/external/servers/<id>/secret`).

## Writing a plugin
```
my-plugin/
  jarvis-plugin.json
  server.py            (an MCP server over stdio)
```
```json
{"schema": 1, "id": "word-count", "name": "Word count", "version": "1.0.0", "description": "Counts words",
 "runtime": "python", "entry": "server.py", "args": [], "network": "none", "env_secrets": []}
```
`runtime`: `python` (started as `python -I -B <entry>` with JARVIS's interpreter), `node`, or `executable` (the
entry file itself). `network: "none"` declares that the plugin needs no network; JARVIS enforces it only where a
sandbox exists (shown in the dashboard). Install with **Extensions -> Plugins -> Look for plugins -> Install**,
then **Activate**, **List tools** and approve tools. Upgrades keep approvals only for tools that did not change.

## Verification status
| Part | Status |
|---|---|
| stdio client against a server written from the specification (`tests/mcp_stub_server.py`) | tested (real processes) |
| stdio and Streamable HTTP against a server built with the **official Python SDK 2.3.0** | tested here (`JARVIS_TEST_MCP_PYTHON`); also in CI |
| Network sandbox | tested on Linux (connection to a local port refused inside the sandbox) |
| Windows process handling (`taskkill /T`, `CREATE_NEW_PROCESS_GROUP`, `.cmd` programs such as `npx`) | **not yet run on Windows** (MAN-32) |
| Popular community servers (filesystem, GitHub, ...) | **not tested** |

Why JARVIS has its own small client instead of the official SDK: the SDK (2.x) brings an async stack and about 20
packages (pywin32, OpenTelemetry, JWT/crypto, SSE server) for three calls; the own client is stdlib-only and
synchronous, which keeps Light mode small and makes killing a server on STOP simple (ADR 0026).
