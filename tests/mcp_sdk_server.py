"""An MCP server built with the OFFICIAL Python SDK (package `mcp`, 2.x), for the interoperability test.

Not used by JARVIS itself. Runs only when JARVIS_TEST_MCP_PYTHON points to an interpreter that has `mcp`
installed (kept out of JARVIS's own dependencies on purpose). Usage: stdio by default, or `--http <port>`.
"""

import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("jarvis-interop", version="1.0")


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@server.tool()
def shout(text: str) -> str:
    """Upper-case a text."""
    return text.upper()


if __name__ == "__main__":
    if "--http" in sys.argv:
        port = int(sys.argv[sys.argv.index("--http") + 1])
        server.run("streamable-http", host="127.0.0.1", port=port)
    else:
        server.run()
