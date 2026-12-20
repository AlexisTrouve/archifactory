"""`python -m archifactory.mcp MODEL [--source-root CHECKOUT]` — the model's tools over MCP, on stdio.

WHAT : an MCP server (JSON-RPC 2.0, newline-delimited on stdin / stdout) named `archifactory`, announcing the tools
       of archifactory/mcp/tools.py (SPECS) and answering each call with one text block holding the JSON answer;
       a refused call is an MCP tool error (isError) carrying the reason.
WHY  : an agent (Claude Code, Melodicode…) plugs a model in with one line of MCP configuration and nothing else: it
       gets the bounded reads, the candidates and the journal ops — and nothing that validates.
HOW  : the official MCP SDK (`pip install mcp`), low-level server: the tool list is ours (explicit JSON schemas),
       the SDK only carries the protocol (initialize, tools/list, tools/call, ping). stdout is the protocol channel:
       nothing else is ever printed there (diagnostics go to stderr).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _server(tools):
    import mcp.types as types
    from mcp.server.lowlevel import Server

    from archifactory.mcp.tools import SPECS, ToolError

    server = Server("archifactory", version="0.1",
                    instructions="Carte d'architecture d'un projet (blocs, gares, trains, chaînes de responsabilité). "
                                 "Lire par zones (overview, search, read_*), chercher des candidats (chain_candidates), "
                                 "proposer (create_chain, add_chain_step…). Tout ce que vous écrivez est une proposition "
                                 "que l'humain valide ou corrige sur la carte.")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [types.Tool(name=s["name"], description=s["description"], inputSchema=s["inputSchema"]) for s in SPECS]

    # validate_input=False: tools.call checks the arguments itself (French messages, one rule for every transport)
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        try:
            result = tools.call(name, arguments)
        except ToolError as exc:
            raise RuntimeError(str(exc)) from None      # the SDK turns it into an isError result with this text
        return [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    return server


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m archifactory.mcp", description=__doc__.split("\n")[0])
    ap.add_argument("model", type=Path, help="the *.archifactory.json model (its journal sits next to it)")
    ap.add_argument("--source-root", type=Path, help="checkout of the code base, read at the model's commit (read_code)")
    args = ap.parse_args(argv)

    import anyio
    from mcp.server.stdio import stdio_server

    from archifactory.mcp.tools import AgentTools

    tools = AgentTools(args.model.resolve(), args.source_root)
    server = _server(tools)
    print(f"archifactory mcp: {args.model.name}, journal {tools.session.path.name}", file=sys.stderr)

    async def run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
