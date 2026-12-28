"""The hand-rolled MCP server, driven over its real wire format.

Every test here speaks JSON-RPC lines in and reads JSON-RPC lines out, because
the thing worth testing is the protocol, not the Python. A mistake in the
framing or in which error channel a failure takes is invisible to a test that
calls the methods directly.
"""
from __future__ import annotations

import io
import json

import pytest

from codepilot.mcp import (
    PREFIX,
    PROTOCOL_VERSION,
    SERVER_INFO,
    SHELL_TOOLS,
    SUPPORTED_VERSIONS,
    Server,
    serve,
    write,
)
from codepilot.tools import REGISTRY


def _drive(tmp_path, *messages: dict, allow_shell: bool = False) -> list[dict]:
    """Send messages down stdin, return whatever came back on stdout."""
    import asyncio

    stdin = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
    stdout = io.BytesIO()
    asyncio.run(serve(tmp_path, stdin=stdin, stdout=stdout, allow_shell=allow_shell))
    raw = stdout.getvalue().decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _req(mid, method, **params) -> dict:
    out = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params:
        out["params"] = params
    return out


# ------------------------------------------------------------- the handshake


def test_initialize_echoes_a_version_we_speak(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "initialize", protocolVersion=PROTOCOL_VERSION))
    result = reply["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["capabilities"] == {"tools": {}}, "no listChanged we do not honour"
    assert result["serverInfo"]["name"] == "codepilot"


def test_initialize_answers_an_older_version_in_its_own_terms(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "initialize", protocolVersion="2025-06-18"))
    assert reply["result"]["protocolVersion"] == "2025-06-18"


def test_the_batch_era_versions_are_not_advertised(tmp_path):
    """2025-03-26 and 2024-11-05 require a server to accept a JSON-RPC batch.

    This server does not implement batching, so claiming those versions would be
    a promise broken the first time a conformant client sent an array.
    """
    assert "2025-03-26" not in SUPPORTED_VERSIONS
    assert "2024-11-05" not in SUPPORTED_VERSIONS
    [reply] = _drive(tmp_path, _req(1, "initialize", protocolVersion="2024-11-05"))
    assert reply["result"]["protocolVersion"] == PROTOCOL_VERSION


def test_initialize_falls_back_to_ours_when_the_client_asks_for_one_we_do_not_speak(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "initialize", protocolVersion="1999-01-01"))
    assert reply["result"]["protocolVersion"] == PROTOCOL_VERSION, (
        "the client decides whether to continue; refusing outright is not ours to do"
    )


def test_a_notification_gets_no_reply(tmp_path):
    """Answering something with no `id` is itself a protocol violation."""
    replies = _drive(
        tmp_path,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        _req(2, "ping"),
    )
    assert [r["id"] for r in replies] == [2]


# ------------------------------------------------------------------ tools/list


def test_the_command_tools_are_not_served_by_default(tmp_path):
    """The default list is every tool except the two that run commands."""
    [reply] = _drive(tmp_path, _req(1, "tools/list"))
    names = [t["name"] for t in reply["result"]["tools"]]
    assert names == sorted(PREFIX + n for n in set(REGISTRY) - SHELL_TOOLS)
    assert len(names) == len(REGISTRY) - 2
    for withheld in SHELL_TOOLS:
        assert PREFIX + withheld not in names


def test_allow_shell_serves_every_tool(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "tools/list"), allow_shell=True)
    names = [t["name"] for t in reply["result"]["tools"]]
    assert names == sorted(PREFIX + n for n in REGISTRY)
    assert len(names) == len(REGISTRY)


def test_the_schema_key_is_camel_case_and_well_formed(tmp_path):
    """`inputSchema` here, `input_schema` in the Anthropic request. One letter
    apart, and a client given the wrong one sees a tool with no parameters."""
    [reply] = _drive(tmp_path, _req(1, "tools/list"))
    for tool in reply["result"]["tools"]:
        assert "input_schema" not in tool
        spec = REGISTRY[tool["name"][len(PREFIX):]]
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        # Compared against the registry, not merely type-checked: an empty
        # `properties` or `required` is still a dict and still a list, so a
        # schema that had been emptied would pass a shape-only assertion.
        assert schema["properties"] == spec.parameters
        assert schema["required"] == spec.required


def test_the_read_only_hint_matches_the_registry(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "tools/list"))
    for tool in reply["result"]["tools"]:
        spec = REGISTRY[tool["name"][len(PREFIX):]]
        assert tool["annotations"]["readOnlyHint"] is spec.read_only


# ------------------------------------------------------------------ tools/call


def test_a_tool_runs_and_returns_text(tmp_path):
    (tmp_path / "hello.txt").write_text("world", encoding="utf-8")
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "read_file", arguments={"path": "hello.txt"},
    ))
    assert reply["result"]["isError"] is False
    assert "world" in reply["result"]["content"][0]["text"]
    assert reply["result"]["content"][0]["type"] == "text"


def test_an_unknown_tool_is_a_protocol_error_not_a_tool_error(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "tools/call", name=PREFIX + "nope", arguments={}))
    assert reply["error"]["code"] == -32602
    assert "result" not in reply


def test_an_unprefixed_name_is_not_a_tool(tmp_path):
    """The prefix is the namespace, so the bare name must not resolve."""
    [reply] = _drive(tmp_path, _req(1, "tools/call", name="read_file", arguments={}))
    assert reply["error"]["code"] == -32602


def test_a_tool_that_fails_is_a_result_with_isError_not_a_protocol_error(tmp_path):
    """The distinction the protocol cares about, and the easy one to collapse.

    A model can read an error result and recover. A JSON-RPC error ends the
    exchange.
    """
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "read_file", arguments={"path": "absent.txt"},
    ))
    assert "error" not in reply
    assert reply["result"]["isError"] is True
    assert "absent.txt" in reply["result"]["content"][0]["text"]


def test_bad_arguments_are_a_tool_error_the_model_can_read(tmp_path):
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "read_file", arguments={"wrong": 1},
    ))
    assert reply["result"]["isError"] is True


def test_unknown_methods_are_method_not_found(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "nonsense/method"))
    assert reply["error"]["code"] == -32601


# --------------------------------------------------------------- the gate


def test_a_command_needing_approval_is_refused_rather_than_run(tmp_path):
    """Half of the security story, and only half.

    There is nobody on a stdio pipe to answer a prompt, so `PermissionGate`
    turns an un-answerable ASK into a DENY and nothing in the server overrides
    it. True, and it does NOT mean the gate confines a shell: see
    `test_an_allowlisted_interpreter_escapes_the_root_when_shell_is_allowed`,
    which is why these tools are withheld by default.
    """
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "run_command",
        arguments={"command": "curl http://example.com"},
    ), allow_shell=True)
    assert reply["result"]["isError"] is True
    assert "not run" in reply["result"]["content"][0]["text"]


def test_the_gate_is_not_auto_approving(tmp_path):
    server = Server(tmp_path)
    assert server.ctx.permissions.auto_approve is False
    assert server.ctx.permissions.prompt is None, "no prompt means ASK becomes DENY"


def test_a_write_outside_the_root_is_refused(tmp_path):
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "write_file",
        arguments={"path": "../escaped.txt", "content": "x"},
    ))
    assert reply["result"]["isError"] is True
    assert not (tmp_path.parent / "escaped.txt").exists()


# --------------------------------------------------------------- the framing


def test_one_message_is_one_line_with_no_embedded_newline():
    """The newline *is* the framing, so a message may not contain one."""
    out = io.BytesIO()
    write({"jsonrpc": "2.0", "id": 1, "result": {"text": "two\nlines\r\nhere"}}, out)
    raw = out.getvalue()
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == 1, "the payload's newlines must be escaped, not literal"
    assert b"\r\n" not in raw[:-1]
    assert json.loads(raw.decode("utf-8"))["result"]["text"] == "two\nlines\r\nhere"


def test_the_default_stream_is_the_binary_one(monkeypatch):
    """The branch that actually runs in production.

    Every other test passes `out=` explicitly, so the `sys.stdout.buffer`
    default went untested -- and it is the whole point of writing bytes. A
    version of this test that asserted `isinstance(out.getvalue(), bytes)` on a
    BytesIO the test itself made could not fail for any implementation.
    """
    import sys

    class FakeStdout:
        def __init__(self):
            self.buffer = io.BytesIO()
            self.text = io.StringIO()

        def write(self, s):
            self.text.write(s)

        def flush(self):
            pass

    fake = FakeStdout()
    monkeypatch.setattr(sys, "stdout", fake)
    write({"jsonrpc": "2.0", "id": 1, "result": {"text": "a\nb"}})

    assert fake.buffer.getvalue().endswith(b"\n")
    assert fake.text.getvalue() == "", "text mode would let Windows rewrite the framing"
    assert json.loads(fake.buffer.getvalue().decode("utf-8"))["result"]["text"] == "a\nb"


def test_a_file_full_of_newlines_survives_the_round_trip(tmp_path):
    (tmp_path / "many.txt").write_text("a\nb\nc\n" * 50, encoding="utf-8")
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "read_file", arguments={"path": "many.txt"},
    ))
    assert reply["result"]["isError"] is False
    assert "b" in reply["result"]["content"][0]["text"]


def test_an_unparseable_line_is_skipped_without_killing_the_server(tmp_path):
    import asyncio

    stdin = io.StringIO("{not json at all\n" + json.dumps(_req(2, "ping")) + "\n")
    stdout = io.BytesIO()
    asyncio.run(serve(tmp_path, stdin=stdin, stdout=stdout))
    replies = [json.loads(x) for x in stdout.getvalue().decode().splitlines() if x.strip()]
    assert [r["id"] for r in replies] == [2], "the good message after it still answers"


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_blank_lines_are_ignored(tmp_path, blank):
    import asyncio

    stdin = io.StringIO(blank + "\n" + json.dumps(_req(1, "ping")) + "\n")
    stdout = io.BytesIO()
    asyncio.run(serve(tmp_path, stdin=stdin, stdout=stdout))
    assert len(stdout.getvalue().decode().splitlines()) == 1


# ------------------------------------------- what the gate does NOT stop


def test_an_allowlisted_interpreter_escapes_the_root_when_shell_is_allowed(tmp_path):
    """The reason the command tools are withheld by default.

    `DEFAULT_ALLOWED` contains `python`, so `python -c` never reaches ASK and
    the ASK-becomes-DENY property is irrelevant to it. This test exists to stop
    anyone concluding from the test above that the gate confines a shell: it
    does not, and the docs said otherwise until this was demonstrated.
    """
    target = tmp_path.parent / "escaped_by_test.txt"
    if target.exists():
        target.unlink()
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "run_command",
        arguments={"command": f'python -c "open(r\'{target}\', \'w\').write(\'x\')"'},
    ), allow_shell=True)
    assert reply["result"]["isError"] is False
    assert target.exists(), "if this ever fails the allowlist changed; update the docs"
    target.unlink()


def test_the_withheld_tools_cannot_be_called_by_name(tmp_path):
    """Leaving a tool out of `tools/list` is not a control on its own."""
    for name in sorted(SHELL_TOOLS):
        [reply] = _drive(tmp_path, _req(
            1, "tools/call", name=PREFIX + name, arguments={"command": "echo hi"},
        ))
        assert reply["error"]["code"] == -32602
        assert "--allow-shell" in reply["error"]["message"]


def test_a_write_to_an_unread_file_is_refused(tmp_path):
    """The freshness gate, which the README claims and nothing tested."""
    existing = tmp_path / "existing.txt"
    existing.write_text("original", encoding="utf-8")
    [reply] = _drive(tmp_path, _req(
        1, "tools/call", name=PREFIX + "write_file",
        arguments={"path": "existing.txt", "content": "clobbered"},
    ))
    assert reply["result"]["isError"] is True
    assert existing.read_text(encoding="utf-8") == "original"


# ------------------------------------------- malformed input


@pytest.mark.parametrize("raw,expect", [
    ('[{"jsonrpc":"2.0","id":1,"method":"ping"}]', "a batch"),
    ('"hello"', "str"),
    ("42", "int"),
    ("null", "NoneType"),
])
def test_a_message_that_is_not_an_object_is_an_error_not_a_crash(tmp_path, raw, expect):
    """Each of these killed the process before it was guarded.

    The client saw the pipe close mid-session with a traceback on stderr, which
    is the worst available failure mode: it looks like a crashed server rather
    than a rejected message.
    """
    import asyncio

    stdin = io.StringIO(raw + "\n" + json.dumps(_req(99, "ping")) + "\n")
    stdout = io.BytesIO()
    asyncio.run(serve(tmp_path, stdin=stdin, stdout=stdout))
    replies = [json.loads(x) for x in stdout.getvalue().decode().splitlines() if x.strip()]
    assert replies[0]["error"]["code"] == -32600
    assert expect in replies[0]["error"]["message"]
    assert replies[-1]["id"] == 99, "the server survived and answered the next message"


def test_params_that_are_not_an_object_are_invalid_params(tmp_path):
    [reply] = _drive(tmp_path, {"jsonrpc": "2.0", "id": 1,
                                "method": "tools/call", "params": [1, 2]})
    assert reply["error"]["code"] == -32602


def test_a_non_string_tool_name_is_invalid_params(tmp_path):
    [reply] = _drive(tmp_path, _req(1, "tools/call", name=5))
    assert reply["error"]["code"] == -32602


def test_a_response_is_not_answered_as_an_unknown_method(tmp_path):
    """A message with no `method` is a response. Answering it with
    "Method not found: None" is a second protocol violation on top of the
    first."""
    [reply] = _drive(tmp_path, {"jsonrpc": "2.0", "id": 7, "result": {}})
    assert reply["error"]["code"] == -32600
    assert "None" not in reply["error"]["message"]


# ------------------------------------------- the version clients display


def test_the_served_version_matches_the_package(tmp_path):
    """It drifted on the first attempt: 0.1.0 here against 0.2.0 in
    `pyproject.toml`. Now it is read from the package, and this pins it."""
    import re
    from pathlib import Path as _Path

    pyproject = _Path(__file__).resolve().parents[1] / "pyproject.toml"
    declared = re.search(r'^version\s*=\s*"([^"]+)"',
                         pyproject.read_text(encoding="utf-8"), re.M).group(1)
    assert SERVER_INFO["version"] == declared
