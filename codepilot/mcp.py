"""CodePilot's tools, served over MCP on stdio.

    python -m codepilot.mcp --root /path/to/repo

Any MCP client -- Claude Code, Claude Desktop -- can then use this repository's
eleven tools: the read-before-write freshness gate, the containment check, the
checkpointed edits and the permission-gated shell.

**Hand-rolled on purpose, with no SDK.** MCP over stdio is newline-delimited
JSON-RPC 2.0, and a tool server answers three methods and `ping`.
Writing them out keeps the mapping from this project's `@tool` registry to the
protocol visible, which is the part worth reading; an SDK would hide exactly
that. Implemented against the 2025-11-25 specification -- the newest published
version (2026-07-28) is stateless, replacing the handshake with `server/discover`
and per-request `_meta`, which is a different server and not what clients speak
today.

**What the protocol asks for, and is easy to get wrong**

* One JSON message per line, UTF-8, and **no embedded newlines**. Nothing but
  MCP messages may go to stdout -- a stray `print` corrupts the stream -- so
  diagnostics go to stderr, which the client is told not to read as failure.
  The bytes are written through `stdout.buffer`, because Python's text mode
  would turn every `\n` into `\r\n` on Windows and desynchronise the framing.
* Version negotiation: echo the client's `protocolVersion` when it is one we
  speak, otherwise answer with ours and let the client decide whether to
  continue.
* `notifications/initialized` carries no `id`, so it gets no reply. Answering a
  notification is itself a protocol violation.
* **Two separate error channels, and the distinction is the interesting one.**
  A tool that *ran and failed* is a normal result with `isError: true`, which
  the model reads and recovers from. Only a malformed request or an unknown
  tool is a JSON-RPC `error`. Collapsing the two either hides failures from the
  model or ends the session over a bad argument.

**Tool names are prefixed `codepilot_`.** The registry's names -- `read_file`,
`write_file`, `search` -- are the right names inside this project and the wrong
ones on a client that has its own `read_file` and several other servers
connected. The prefix is the namespace.

**The command tools are not served by default, and the reason is worth stating
plainly, because the first version of this file got it wrong.**

`PermissionGate` does refuse what it cannot put to a human: it is built here
with `auto_approve=False` and no `prompt`, nothing overrides either, and a stdio
pipe has nobody to ask, so an ASK becomes a DENY. All true -- and it does not
make this safe, because `DEFAULT_ALLOWED` contains `python`, `node`, `make`,
`go` and `cargo`. Those never reach ASK; they are ALLOWed outright. A client
calling `run_command` with `python -c "..."` therefore gets arbitrary code
execution as the user, on the first call, with no prompt and no containment --
demonstrated, not supposed: it read a file outside the root and wrote another.
`run_tests` takes an arbitrary command through the same gate, so it is a second
door to the same room. `permissions.py` says as much about itself ("not a
security boundary"); the claim that used to stand here quoted the allowlist and
dropped that caveat.

That gate is built for the user's own agent working in the user's own
repository. A client on a pipe is a different trust context and has not earned
the same shell, so `run_command` and `run_tests` are withheld unless `--allow-shell`
asks for them. By default nine tools are served, all of them confined to the
workspace: reads, searches, and writes that stay inside the root by the
containment check and are refused unless the file was read in full first.

With `--allow-shell`, the client can run anything `python` can run. That is the
honest description of the flag, and it is in `--help`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from codepilot.events import EventStream
from codepilot.permissions import PermissionGate
from codepilot.sandbox.local import LocalSandbox
from codepilot.tools import REGISTRY, ToolContext, execute
from codepilot.workspace import Workspace

#: The specification this server implements.
PROTOCOL_VERSION = "2025-11-25"

#: Versions answered in their own terms rather than refused. Deliberately stops
#: at 2025-06-18: that is the release which *removed* JSON-RPC batching, and
#: 2025-03-26 and 2024-11-05 both require a server to accept a top-level array
#: of messages. This server does not implement batching, so advertising those
#: two would be a promise it breaks by returning an error to a conformant
#: client. (They also predate `annotations` and `serverInfo.title`.)
SUPPORTED_VERSIONS = (PROTOCOL_VERSION, "2025-06-18")

#: Tools withheld unless `--allow-shell`. Both take an arbitrary command string
#: and the allowlist that guards them admits interpreters. See the docstring.
SHELL_TOOLS = frozenset({"run_command", "run_tests"})

#: Prefix for every exposed tool. The registry's bare names would collide with
#: the client's own tools and with every other connected server's.
PREFIX = "codepilot_"

def _package_version() -> str:
    """The version clients display. Read from the package so it cannot drift
    from `pyproject.toml`, which is exactly what it did on the first attempt."""
    try:
        from importlib.metadata import version

        return version("codepilot")
    except Exception:
        # Not installed (the usual case: run from a checkout). Read the file.
        import re

        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        try:
            found = re.search(
                r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.M
            )
        except OSError:
            return "0+unknown"
        return found.group(1) if found else "0+unknown"


SERVER_INFO = {
    "name": "codepilot",
    "title": "CodePilot",
    "version": _package_version(),
    "description": "Repository tools with a read-before-write gate.",
}

INSTRUCTIONS = (
    "Tools for working inside one repository checkout. Read a file before "
    "editing it: edits match exact strings, and a write to a file you have not "
    "read in full is refused. Paths stay inside the repository root."
)

# JSON-RPC error codes.
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


class Server:
    """One repository, served over one stdio pipe."""

    def __init__(self, root: Path, allow_shell: bool = False) -> None:
        self.root = root
        self.allow_shell = allow_shell
        #: What `tools/list` offers and `tools/call` will resolve. Withholding a
        #: tool from the list is not enough on its own -- a client may call a
        #: name it was never offered -- so both read this.
        self.served = tuple(
            sorted(REGISTRY if allow_shell else set(REGISTRY) - SHELL_TOOLS)
        )
        self.ctx = ToolContext(
            workspace=Workspace(root=root, session_id="mcp"),
            sandbox=LocalSandbox(root=root),
            # No prompt and no auto-approve: an ASK becomes a DENY. See the
            # module docstring.
            permissions=PermissionGate(),
            events=EventStream(),
        )

    # -- the protocol ----------------------------------------------------

    def tool_list(self) -> list[dict[str, Any]]:
        """The registry, as MCP describes tools.

        `inputSchema` is camelCase here and `input_schema` in the Anthropic
        request the agent sends; the two formats are otherwise the same object,
        which is why this translation is six lines rather than a module.
        """
        out = []
        for name in self.served:
            spec = REGISTRY[name]
            out.append({
                "name": PREFIX + name,
                "description": spec.description,
                "inputSchema": {
                    "type": "object",
                    "properties": spec.parameters,
                    "required": spec.required,
                },
                # A hint, not a guarantee: the client is right to treat it as
                # untrusted. The gate, not the annotation, is what enforces it.
                "annotations": {"readOnlyHint": spec.read_only},
            })
        return out

    async def call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise _Invalid("`params` must be an object.")
        name = params.get("name")
        if not isinstance(name, str):
            raise _Invalid("`params.name` must be a string naming a tool.")
        bare = name[len(PREFIX):] if name.startswith(PREFIX) else None
        if bare not in self.served:
            withheld = (
                " `run_command` and `run_tests` are not served; start the server"
                " with --allow-shell to expose them."
                if bare in SHELL_TOOLS
                else ""
            )
            raise _Invalid(
                f"Unknown tool: {name!r}. Available: "
                f"{', '.join(PREFIX + n for n in self.served)}.{withheld}"
            )
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise _Invalid("`arguments` must be an object.")

        call = _Call(id="mcp", name=bare, arguments=arguments)
        block = await execute(self.ctx, call)
        # `execute` never raises: a refused permission, a stale read or a bug
        # all come back as a result the caller can read. That maps exactly onto
        # `isError`, which is why nothing here catches anything.
        return {
            "content": [{"type": "text", "text": str(block.get("content", ""))}],
            "isError": bool(block.get("is_error")),
        }

    async def handle(self, message: Any) -> dict[str, Any] | None:
        """One request in, one response out -- or None for a notification.

        The parameter is deliberately `Any`: it is whatever `json.loads`
        returned from a line the client sent, which is to say anything at all.
        The first version of this method assumed a dict and took the process
        down on a bare string, a number, `null`, or a JSON-RPC batch -- a client
        would see the pipe close mid-session with a traceback on stderr. A
        server does not get to assume its input is well formed.
        """
        if not isinstance(message, dict):
            # A top-level array is a JSON-RPC batch, which this server does not
            # implement; see SUPPORTED_VERSIONS. Anything else is simply not a
            # request. Neither carries an id we could answer to, so the reply is
            # the spec's id-less error.
            kind = "a batch" if isinstance(message, list) else type(message).__name__
            return _err(None, INVALID_REQUEST, f"Invalid Request: expected an object, got {kind}.")

        mid = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if not isinstance(method, str):
            # No method means this is a response, not a request. This server
            # sends no requests, so it should never receive one; answering it
            # as an unknown method would be a second violation on top.
            if mid is None:
                return None
            return _err(mid, INVALID_REQUEST, "Invalid Request: no method.")

        if mid is None:
            # A notification. `notifications/initialized` is the expected one;
            # answering any of them would itself break the protocol.
            return None

        try:
            if method == "initialize":
                asked = params.get("protocolVersion")
                return _ok(mid, {
                    "protocolVersion": asked if asked in SUPPORTED_VERSIONS else PROTOCOL_VERSION,
                    # No `listChanged`: this list is fixed for the process's
                    # life, and declaring a notification we never send would be
                    # a promise broken quietly.
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                })
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                return _ok(mid, {"tools": self.tool_list()})
            if method == "tools/call":
                return _ok(mid, await self.call_tool(params))
        except _Invalid as exc:
            return _err(mid, INVALID_PARAMS, str(exc))
        return _err(mid, METHOD_NOT_FOUND, f"Method not found: {method!r}")


class _Invalid(Exception):
    """A request this server cannot act on: a JSON-RPC error, not a tool error."""


class _Call:
    """What `tools.execute` expects of a tool call."""

    def __init__(self, id: str, name: str, arguments: dict[str, Any]) -> None:
        self.id, self.name, self.arguments = id, name, arguments


def _ok(mid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def write(message: dict[str, Any], out=None) -> None:
    """One message, one line, as bytes.

    Bytes rather than text because text mode rewrites "\\n" as "\\r\\n" on
    Windows, and the framing is the newline. `json.dumps` emits no raw
    newlines, so the one we append is the only one on the line.
    """
    stream = out if out is not None else sys.stdout.buffer
    stream.write(json.dumps(message).encode("utf-8") + b"\n")
    stream.flush()


async def serve(root: Path, stdin=None, stdout=None, allow_shell: bool = False) -> int:
    """Read requests until stdin closes.

    One message at a time, in order. A long `run_command` therefore blocks every
    later message, `ping` included, until it finishes -- see D51.
    """
    server = Server(root, allow_shell=allow_shell)
    source = stdin if stdin is not None else sys.stdin
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError as exc:
            # No id to answer to, so there is nobody to send an error to.
            print(f"codepilot-mcp: unparseable message: {exc}", file=sys.stderr)
            continue
        response = await server.handle(message)
        if response is not None:
            write(response, stdout)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path.cwd(),
                    help="the repository to serve (default: the current directory)")
    ap.add_argument(
        "--allow-shell", action="store_true",
        help="also serve run_command and run_tests. These take an arbitrary "
             "command, and the allowlist guarding them admits python, node, make "
             "and cargo, so this gives the client arbitrary code execution as you, "
             "outside the repository root. Off by default.",
    )
    args = ap.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        print(f"codepilot-mcp: not a directory: {root}", file=sys.stderr)
        return 2
    shell = " (+shell: the client can run arbitrary commands)" if args.allow_shell else ""
    print(f"codepilot-mcp: serving {root}{shell}", file=sys.stderr)
    import asyncio
    return asyncio.run(serve(root, allow_shell=args.allow_shell))


if __name__ == "__main__":
    raise SystemExit(main())
