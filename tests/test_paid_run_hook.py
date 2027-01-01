"""The PreToolUse gate that stops an unasked-for paid run.

Driven three ways on purpose: `verdict()` directly, because that is where the
reasoning lives; the runbook's own commands read out of `bench/STUDY_PLAN.md`,
so the claim "these are the documented commands" is checked rather than
asserted; and the hook as a real subprocess, because exit 2 is the part the
harness acts on and an import-time error would never show up in the other two.

An earlier version of this file hard-coded four commands and described them as
copied from the runbook. They were paraphrases -- several flags short -- and
the runbook has eight `codepilot.bench.run` commands, not four. Nothing
compared the two, so the docstring's "if this file stops matching that
document, trust the document" could not be acted on. It is now read from the
document.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / ".claude" / "hooks" / "paid-runs-are-deliberate.py"
STUDY_PLAN = REPO / "bench" / "STUDY_PLAN.md"

#: How the two mirror tests below read `cli.py`'s subparsers. One pattern, in
#: one place, because it was wrong in two places at once: the character class
#: has to match every name argparse accepts, and a name it does not match is
#: not reported missing -- it is absent, and the mirror passes.
_ADD_PARSER = re.compile(r'sub\.add_parser\(\s*"([A-Za-z0-9_-]+)"')


def _load():
    spec = importlib.util.spec_from_file_location("_paid_run_hook", HOOK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load()


def _run(payload: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=120,
    )


# ── the runbook's own commands, read from the runbook ────────────────────────

_BLOCK = re.compile(
    r"<!-- runbook:([a-z-]+) -->\s*\n```bash\n(.*?)\n```", re.DOTALL
)


def _runbook_commands() -> dict[str, list[str]]:
    text = STUDY_PLAN.read_text(encoding="utf-8")
    found: dict[str, list[str]] = {}
    for name, block in _BLOCK.findall(text):
        found[name] = [
            line.strip()
            for line in block.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
    return found


RUNBOOK = _runbook_commands()

#: Which marked runbook steps spend money. Derived by reading the plan: the
#: harness check uses the free arms, the dry runs carry --dry-run, and the
#: canary and main run are the two that bill.
PAID_STEPS = {"canary", "main"}
FREE_STEPS = {"harness-check", "dry-run"}


def test_the_runbook_blocks_were_found():
    """If the markers move, every parametrised test below silently vanishes."""
    assert set(RUNBOOK) >= PAID_STEPS | FREE_STEPS, (
        f"expected runbook markers {sorted(PAID_STEPS | FREE_STEPS)}, "
        f"found {sorted(RUNBOOK)}"
    )
    for name in PAID_STEPS | FREE_STEPS:
        assert RUNBOOK[name], f"runbook block {name!r} is empty"


@pytest.mark.parametrize("step", sorted(FREE_STEPS))
def test_the_free_runbook_steps_are_allowed(step):
    for command in RUNBOOK[step]:
        allowed, why = hook.verdict(command)
        assert allowed, f"blocked a free runbook command ({step}): {why}\n{command}"


@pytest.mark.parametrize("step", sorted(PAID_STEPS))
def test_the_paid_runbook_steps_are_blocked(step):
    for command in RUNBOOK[step]:
        allowed, _ = hook.verdict(command)
        assert not allowed, f"let a paid runbook command through ({step})\n{command}"


def test_both_dry_runs_are_covered():
    """The stderr tells the reader to do BOTH dry runs; there are two."""
    assert len(RUNBOOK["dry-run"]) == 2, (
        "the runbook's dry-run block no longer holds two commands; the hook's "
        "refusal message says 'both dry runs'"
    )


def test_the_recovery_step_is_not_blocked():
    """--break-stale-lock is runbook step 7 and is free.

    It releases a lock and returns before any model check
    (`codepilot/bench/run.py:230-236`). The first version of this gate blocked
    it -- refusing the recovery command you reach for when a paid run has
    already died, which is the worst possible moment to be stopped by a gate
    about spending.
    """
    allowed, why = hook.verdict(
        "python -m codepilot.bench.run --break-stale-lock"
    )
    assert allowed, why


# ── the dangerous defaults ───────────────────────────────────────────────────


def test_a_bare_bench_run_is_blocked():
    """--arms defaults to the paid arms, so an omitted flag bills."""
    allowed, why = hook.verdict("python -m codepilot.bench.run --sample 20")
    assert not allowed
    assert "defaults" in why


def test_the_suite_runner_bills_with_no_flags_at_all():
    """Worse than bench.run, and the first version of the gate did not see it.

    `--arms` defaults to ["loop"] and `--max-total-usd` to 5.00
    (`codepilot/bench/suite/runner.py:357,366`).
    """
    allowed, why = hook.verdict("python -m codepilot.bench.suite.runner")
    assert not allowed
    assert "5.00" in why


def test_the_suite_runner_is_not_covered_by_the_bench_run_rule():
    """Exact module matching, so one target cannot stand in for another.

    `codepilot.bench.run` is a prefix of nothing here, but `--arms loop` is not
    in FREE_BENCH_ARMS either, so applying bench.run's rule would have given a
    nonsensical reason even when it blocked.
    """
    assert "codepilot.bench.suite.runner" in hook.TARGETS
    assert hook.TARGETS["codepilot.bench.suite.runner"] is not hook.TARGETS[
        "codepilot.bench.run"
    ]


# ── one rule per entry point ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "python -m codepilot.cli sessions",
        "python -m codepilot.cli undo",
        "python -m codepilot.cli export --session abc",
        "python -m codepilot.cli doctor",
        "python -m codepilot.cli serve --port 8000",
        "codepilot sessions",
    ],
)
def test_the_free_cli_subcommands_are_allowed(command):
    """The first version refused all of these.

    It applied bench.run's rule to `codepilot.cli`, so `sessions` was blocked
    with the reason "--arms defaults to agent and agentless" -- naming a flag
    that module does not have, and leaving the spend override as the only way
    past for a command that lists sessions.
    """
    allowed, why = hook.verdict(command)
    assert allowed, f"blocked free CLI work: {command!r} ({why})"


@pytest.mark.parametrize(
    "command",
    [
        "python -m codepilot.cli run 'fix the bug'",
        "python -m codepilot.cli chat",
        "python -m codepilot.cli doctor --live",
        "codepilot run 'fix the bug'",
        "python -m codepilot.integrations.github.solve https://x/y/issues/1",
    ],
)
def test_the_paid_cli_paths_are_blocked(command):
    allowed, _ = hook.verdict(command)
    assert not allowed, f"let a paid CLI path through: {command!r}"


def test_the_console_script_is_covered():
    """pyproject declares `codepilot = "codepilot.cli:main"`.

    An installed console script reaches the CLI with no `-m` for a gate keyed
    on `-m` to see. Not installed in this checkout; `pip install -e .` makes it
    live, which is not a thing to discover afterwards.
    """
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert 'codepilot = "codepilot.cli:main"' in pyproject, (
        "the console script changed; update CONSOLE_SCRIPTS in the hook"
    )
    allowed, _ = hook.verdict("codepilot run 'x'")
    assert not allowed


# ── the ways round it ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        # An interpreter reached by path, which is how this project's own venv
        # is invoked on Windows. The leading path and the .exe each broke the
        # first version's pattern on their own.
        ".venv/Scripts/python.exe -m codepilot.bench.run --sample 20",
        ".venv\\\\Scripts\\\\python.exe -m codepilot.bench.run --sample 20",
        "/usr/bin/python3 -m codepilot.bench.run --sample 20",
        "./.venv/bin/python -m codepilot.bench.run --sample 20",
        "python.exe -m codepilot.bench.run --sample 20",
        # Interpreter flags that take a separate value.
        "python -X utf8 -m codepilot.bench.run --sample 20",
        "python -W ignore -m codepilot.bench.run --sample 20",
        # -m with no space is valid Python.
        "python -mcodepilot.bench.run --sample 20",
        # Quoting and nesting.
        "'python' -m codepilot.bench.run --sample 20",
        'bash -c "python -m codepilot.bench.run --sample 20"',
        "bash -lc 'python -m codepilot.bench.run --sample 20'",
        'python -c "from codepilot.bench.run import main; main()"',
        # Shell operators with no surrounding space. shlex.split does not
        # break on these, so all four of these escaped a tokenising gate too.
        "cd /repo;python -m codepilot.bench.run --sample 20",
        "true&&python -m codepilot.bench.run --sample 20",
        "echo x|python -m codepilot.bench.run --sample 20",
        "(python -m codepilot.bench.run --sample 20)",
        # With space, for completeness.
        "cd /repo && python -m codepilot.bench.run --sample 20",
        "nohup python -m codepilot.bench.run --sample 20 &",
        "PYTHONPATH=. python -m codepilot.bench.run --sample 20",
        "uv run python -m codepilot.bench.run --sample 20",
        # A free command followed by a paid one.
        "python -m codepilot.bench.run --dry-run; "
        "python -m codepilot.bench.run --sample 20",
    ],
)
def test_the_ways_round_it_are_covered(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"escaped the gate: {command!r} ({why})"


def test_a_mixed_arm_list_is_not_free():
    """gold with agent is a paid run.

    Guarding the subset test: relaxing `arms <= FREE_BENCH_ARMS` to an
    intersection would let this through, and nothing else here would notice.
    """
    allowed, why = hook.verdict(
        "python -m codepilot.bench.run --sample 20 --arms gold agent"
    )
    assert not allowed, why
    assert "agent" in why


def test_help_is_read_per_invocation_not_per_line():
    """`grep -h` after a live run is not asking the run for help.

    The first version tested for `-h` anywhere in the command, so piping a
    paid run into `grep -h` read as a help request and was allowed.
    """
    allowed, _ = hook.verdict(
        "python -m codepilot.bench.run --sample 20 --arms agent | grep -h resolved"
    )
    assert not allowed


# ── what must NOT be blocked ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest -q",
        "python -m pytest tests/test_runbook.py",
        "python -m bench.analyze_study",
        "python -m bench.drift",
        "git status",
        "ls bench/results",
        # Reading ABOUT the command is not running it.
        "grep -rn codepilot.bench.run docs/",
        "cat bench/STUDY_PLAN.md",
        "sed -n '200,260p' bench/STUDY_PLAN.md",
        "rg codepilot.bench.suite.runner",
        # Asking for help.
        "python -m codepilot.bench.run --help",
        "python -m codepilot.cli run --help",
        "python -m codepilot.bench.suite.runner -h",
    ],
)
def test_ordinary_work_is_not_blocked(command):
    allowed, why = hook.verdict(command)
    assert allowed, f"blocked ordinary work: {command!r} ({why})"


# ── fail closed, and the one place it does not ──────────────────────────────


def test_a_command_it_cannot_parse_is_refused():
    """The two outcomes are not comparable.

    A wrong refusal costs a retry and is visible; a missed paid run costs money
    and is silent until the bill.
    """
    allowed, why = hook.verdict('python -m codepilot.bench.run --arms "agent')
    assert not allowed
    assert "could not be parsed" in why


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "null",
        "[1,2]",
        '{"tool_input":null}',
        '{"tool_input":{"command":null}}',
        '{"tool_input":{"command":123}}',
        '{"tool_input":{"command":[]}}',
        "{}",
        "",
    ],
)
def test_a_malformed_payload_does_not_block_every_command(payload):
    """The opposite direction, and deliberate.

    A payload the hook cannot read is a harness fault, not a spend. Blocking
    every Bash call on it would be worse than the thing guarded against, and
    the first thing anyone would do is switch the hook off.
    """
    assert _run(payload).returncode == 0, f"blocked on {payload!r}"


def test_a_non_bash_tool_is_ignored():
    payload = json.dumps(
        {
            "tool_name": "Edit",
            "tool_input": {"command": "python -m codepilot.bench.run --sample 20"},
        }
    )
    assert _run(payload).returncode == 0


# ── the subprocess the harness actually runs ────────────────────────────────


def test_the_hook_blocks_with_exit_2_and_says_why():
    command = RUNBOOK["main"][0]
    result = _run(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))
    assert result.returncode == 2, (
        "exit 2 is what blocks a PreToolUse call; anything else lets it run"
    )
    assert "spend real money" in result.stderr
    assert "--dry-run" in result.stderr, "a refusal must say how to proceed"
    assert hook.OVERRIDE in result.stderr


def test_the_hook_allows_with_exit_0():
    result = _run(
        json.dumps({"tool_name": "Bash", "tool_input": {"command": "python -m pytest -q"}})
    )
    assert result.returncode == 0
    assert result.stderr == ""


def test_the_refusal_does_not_claim_a_human_approved_anything():
    """The override is a substring match, so a model can type it too.

    An earlier docstring said the gate "makes sure a human chose". It cannot:
    `CLAUDE.md` documents the marker and a model reads `CLAUDE.md`. What it
    buys is that a paid run is explicit and visible rather than accidental,
    and the message has to say the weaker, true thing.
    """
    result = _run(
        json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": RUNBOOK["main"][0]}}
        )
    )
    assert "Ask them first" in result.stderr
    assert "cannot tell who typed it" in result.stderr


# ── the gate must stay tied to the code it describes ────────────────────────


def test_the_free_arms_are_still_the_free_arms():
    source = (REPO / "codepilot" / "bench" / "run.py").read_text(encoding="utf-8")
    assert 'CHECK_ARMS = ("gold", "empty")' in source, (
        "the check arms changed; update FREE_BENCH_ARMS in the hook"
    )
    assert hook.FREE_BENCH_ARMS == {"gold", "empty"}


def test_the_paid_arms_are_still_the_default():
    harness = (REPO / "codepilot" / "bench" / "harness.py").read_text(encoding="utf-8")
    assert 'ARMS = ("agent", "agentless")' in harness
    run_source = (REPO / "codepilot" / "bench" / "run.py").read_text(encoding="utf-8")
    assert 'default=["agent", "agentless"]' in run_source, (
        "if --arms no longer defaults to the paid arms, the hook's reasoning "
        "about a bare run needs rewriting"
    )


def test_the_suite_runner_defaults_are_still_what_the_hook_says():
    source = (REPO / "codepilot" / "bench" / "suite" / "runner.py").read_text(
        encoding="utf-8"
    )
    assert 'default=["loop"]' in source
    assert "default=5.00" in source, (
        "the hook's refusal quotes 5.00 as this module's default ceiling"
    )


def test_the_free_cli_subcommands_match_the_cli():
    """Every name in FREE_CLI_SUBCOMMANDS must be a real subcommand.

    Same character class as the mirror test below, and for the same reason: a
    name with a hyphen or a digit in it must be seen, not skipped.
    """
    source = (REPO / "codepilot" / "cli.py").read_text(encoding="utf-8")
    declared = set(_ADD_PARSER.findall(source))
    assert declared, "could not find any subcommands in cli.py"
    unknown = hook.FREE_CLI_SUBCOMMANDS - declared
    assert not unknown, f"FREE_CLI_SUBCOMMANDS names commands the CLI lacks: {unknown}"


def test_following_the_runbook_never_auto_approves_a_paid_run():
    """The override must not appear in the runbook's own commands.

    If it did, following the runbook would satisfy the gate silently and the
    gate would be decoration. `CLAUDE.md` documents the marker on purpose --
    that is how a person is told to spend deliberately -- so the check is on
    the runbook's commands, not on the repository.
    """
    for step, commands in RUNBOOK.items():
        for command in commands:
            assert hook.OVERRIDE not in command, (
                f"runbook step {step!r} carries the spend override"
            )


def test_the_hook_is_registered():
    settings = json.loads(
        (REPO / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    entries = settings["hooks"]["PreToolUse"]
    referenced = [
        part
        for entry in entries
        for h in entry["hooks"]
        for part in [h.get("command", ""), *h.get("args", [])]
    ]
    assert any("paid-runs-are-deliberate.py" in part for part in referenced), (
        "the hook file exists but nothing runs it"
    )
    assert any(entry.get("matcher") == "Bash" for entry in entries)


# ── the three holes a whole-repo review found ───────────────────────────────
#
# Each of these was ALLOWED by a gate that had already been reviewed, tested
# and called done. They share one shape: the gate read the command a different
# way than argparse or Python would, and every disagreement fell on the
# allowing side. That is the only direction that costs money, so each is now
# driven here rather than described in the docstring.


@pytest.mark.parametrize(
    "command",
    [
        # `--arms` is nargs="+", so argparse keeps the LAST spelling. Reading
        # only the first occurrence saw {gold} and ran {agent, agentless}.
        "python -m codepilot.bench.run --sample 20 --arms gold --arms agent agentless",
        "python -m codepilot.bench.run --arms empty --arms loop",
        # `-C`/`--directory` takes a value, so the first token that does not
        # start with `-` is the VALUE, not the subcommand. argparse read
        # `-C=sessions` and `run`; the gate read `sessions` and allowed it.
        'python -m codepilot.cli -C sessions run "fix it"',
        'codepilot -C export chat',
        'codepilot --directory doctor run "fix it"',
        # `python -c` carries Python source. Re-tokenising it as a shell
        # command made the bare module name in `import codepilot` look like
        # the `codepilot` console script with no subcommand, which is free.
        'python -c "import codepilot; codepilot.bench.run.main()"',
        'python -c "import codepilot.bench.run as r; r.main()"',
        # These two separate the two halves of that fix. A bare `codepilot`
        # after a `;` sits in what a SHELL would call command position, so the
        # command-position check alone still read it as the console script
        # with no subcommand -- free -- and a free verdict stopped the body
        # from ever being examined. Only refusing to tokenise Python source as
        # a shell command in the first place refuses these.
        'python -c "import codepilot.bench.run as r; codepilot; r.main()"',
        'python -c "codepilot; from codepilot.bench.run import main; main()"',
    ],
)
def test_the_gate_agrees_with_the_parser_not_with_itself(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"walked past the spend gate: {command!r} ({why})"


def test_the_read_only_runbook_steps_are_not_blocked():
    """The gate must not refuse the steps the runbook makes mandatory.

    Read out of `bench/STUDY_PLAN.md`, not retyped, so this cannot drift from
    the document the way an earlier version of this file did.

    Both are `python -c`: the harness check reads a local dataset and the
    ledger read reads a local JSONL file. Neither can bill, and the gate
    refused both -- the ledger read at the exact moment a paid run has just
    ended and someone needs to know what it cost. A gate that blocks its own
    runbook teaches people to route around it.
    """
    text = STUDY_PLAN.read_text(encoding="utf-8")
    commands = [
        line.strip().strip("`")
        for line in text.splitlines()
        if "python -c" in line and "codepilot" in line
    ]
    assert len(commands) >= 2, (
        "expected the harness check and the ledger read in the runbook; "
        f"found {len(commands)}"
    )
    for command in commands:
        allowed, why = hook.verdict(command)
        assert allowed, f"the runbook's own read-only step is blocked: {command!r} ({why})"


@pytest.mark.parametrize(
    "command",
    [
        # Still refused: a `-c` body that reaches a billing module, however it
        # spells the path, and one that assembles the path from fragments.
        'python -c "from codepilot.bench.run import main; main()"',
        'python -c "__import__(\'codepilot.bench\'+\'.run\').bench.run.main()"',
        'python -c "import codepilot, os; print(codepilot.__file__)"',
    ],
)
def test_a_c_body_is_free_only_when_every_path_is_named_and_read_only(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"let a -c body through: {command!r} ({why})"


def test_every_cli_subcommand_the_parser_registers_is_classified():
    """`CLI_SUBCOMMANDS` has to mirror `cli.py`, or a new one is invisible.

    `_rule_cli` now finds the subcommand by name. A subcommand the parser
    registers and this set does not would fall to the unknown branch, which
    refuses -- safe, but it would refuse a free one silently and forever, so
    the mirror is checked instead of trusted.

    The character class has to cover every name argparse accepts, not the
    names that happen to be there now. It was `[a-z_]+`, and because the
    pattern ends in a closing quote a name holding anything else -- `run-all`,
    `runAll`, `run2` -- did not match at all, so it was simply absent from
    `registered` and this test stayed green. A mirror that cannot see the
    thing it mirrors is worse than no mirror, because it is believed.
    """
    source = (REPO / "codepilot" / "cli.py").read_text(encoding="utf-8")
    registered = set(_ADD_PARSER.findall(source))
    assert registered, "could not find the subparsers; the parser moved"
    missing = registered - hook.CLI_SUBCOMMANDS
    assert not missing, f"cli.py registers {sorted(missing)}, the hook has never heard of them"
    extra = hook.CLI_SUBCOMMANDS - registered
    assert not extra, f"the hook lists {sorted(extra)}, cli.py no longer registers them"


@pytest.mark.parametrize(
    "command",
    [
        # A token that merely READS `codepilot` is an argument, not the
        # installed console script. Before the command-position check these
        # were refused with "`run` starts an agent turn", naming a subcommand
        # nobody invoked. This is a false-positive fix, not a safety one --
        # dropping the check lets nothing paid through -- so it is asserted as
        # the thing it actually does rather than left looking like a guard.
        "cp codepilot run",
        "ls codepilot && echo done",
        "chmod +x codepilot chat",
    ],
)
def test_codepilot_as_an_argument_is_not_the_console_script(command):
    allowed, why = hook.verdict(command)
    assert allowed, f"refused a command that only names the file: {command!r} ({why})"


# ── four more of the same shape, in the commit that closed the last three ────
#
# The `-c` allowance added above traded a false positive for a bypass with no
# spend cap on it at all. The other three were already here, under a passing
# test each. Same lesson again: the gate read the command differently from the
# thing that would run it, and every disagreement fell on the allowing side.


@pytest.mark.parametrize(
    "command",
    [
        # The module named read-only also holds the class that bills, and
        # `LLMClient()` leaves `max_total_usd` at None, so this was a paid run
        # with no ceiling and a free verdict.
        'python -c "import asyncio; from codepilot.llm import LLMClient; '
        "asyncio.run(LLMClient().chat([{'role':'user','content':'go'}]))\"",
        # One allowed import does not make the rest of the body free.
        'python -c "from codepilot.bench.instances import sample; '
        "import codepilot.llm as L; import asyncio; "
        "[asyncio.run(L.LLMClient().chat([{'role':'user','content':"
        "i['problem_statement']}])) for i in sample(300,0)]\"",
        # Source the gate never sees cannot be called free.
        'python -c "from codepilot.bench.instances import sample; '
        "exec(open('x.py').read())\"",
        # A name the allowance does not list, from a module it does.
        'python -c "from codepilot.llm import LLMClient; LLMClient()"',
        'python -c "from codepilot.llm import *; print(1)"',
        # Binding the module says nothing about what is reached through it.
        'python -c "import codepilot.llm; print(codepilot.llm.Ledger)"',
        'python -c "from codepilot.llm import Ledger; '
        'import importlib; importlib.import_module(\'x\')"',
        # Not a Python program, so there is nothing to read.
        'python -c "from codepilot.llm import Ledger"; oops("',
    ],
)
def test_a_c_body_is_free_only_by_symbol_never_by_module(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"walked past the spend gate: {command!r} ({why})"


def test_the_c_allowance_does_not_name_the_class_that_bills():
    """`codepilot.llm` is not a read-only module and never was.

    It holds `Ledger`, which reads a local JSONL file, and `LLMClient`, whose
    `chat()` calls `litellm.acompletion`. Allowing the module allowed both.
    The allowance is per symbol so that the two can be told apart, and this
    test is what keeps the wrong one out of it.
    """
    source = (REPO / "codepilot" / "llm.py").read_text(encoding="utf-8")
    assert "class LLMClient" in source and "litellm.acompletion" in source, (
        "codepilot/llm.py moved; FREE_C_SYMBOLS assumes the billing client "
        "still lives beside the ledger"
    )
    assert "Ledger" in hook.FREE_C_SYMBOLS["codepilot.llm"]
    assert "LLMClient" not in hook.FREE_C_SYMBOLS["codepilot.llm"]
    for module, names in hook.FREE_C_SYMBOLS.items():
        assert names, f"{module} with no names allows nothing; drop the entry"


@pytest.mark.parametrize(
    "command",
    [
        # argparse accepts `--arms=agent`. A test for a token literally equal
        # to `--arms` does not see it, so the union skipped it entirely.
        "python -m codepilot.bench.run --sample 20 --arms gold --arms=agent",
        "python -m codepilot.bench.run --arms=agent",
        "python -m codepilot.bench.run --arms=gold --arms=agentless",
    ],
)
def test_the_equals_spelling_of_arms_is_read(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"escaped the gate: {command!r} ({why})"


def test_the_equals_spelling_of_arms_is_read_in_the_free_direction_too():
    """The same blindness refused a free run, with a false reason.

    `--arms=gold` was blocked because `--arms` was not found, and the refusal
    then said `--arms` defaults to the paid arms -- about a command that had
    passed `--arms`. A gate that is wrong about what the command says is not
    believed the next time it is right.
    """
    allowed, why = hook.verdict("python -m codepilot.bench.run --arms=gold")
    assert allowed, why
    assert "gold" in why
    blocked = hook.verdict("python -m codepilot.bench.run --arms=agent")[1]
    assert "defaults" not in blocked, (
        "the refusal names a default the command overrode"
    )


@pytest.mark.parametrize(
    "name",
    ["run-all", "runAll", "run2", "run_all"],
)
def test_the_subparser_pattern_sees_every_name_argparse_accepts(name):
    """The mirror test's own reader, checked against names it has to catch.

    A name outside the pattern's character class is not reported missing from
    `CLI_SUBCOMMANDS`; it is not captured at all, so the mirror compares a set
    that silently lacks it and passes. Adding `sub.add_parser("run-all", ...)`
    to `cli.py` left the mirror green. The pattern is tested here so that the
    mirror is testing `cli.py` rather than its own blind spot.
    """
    snippet = f'    x_p = sub.add_parser("{name}", help="h")\n'
    assert _ADD_PARSER.findall(snippet) == [name]


def test_the_subparser_pattern_still_reads_the_real_cli():
    """And the real file, including a registration split over lines."""
    source = (REPO / "codepilot" / "cli.py").read_text(encoding="utf-8")
    assert _ADD_PARSER.findall(source), "the subparsers moved"
    assert set(_ADD_PARSER.findall(source)) == hook.CLI_SUBCOMMANDS
    assert _ADD_PARSER.findall('sub.add_parser(\n    "run-all",\n)') == ["run-all"]


@pytest.mark.parametrize(
    "command",
    [
        # One recognised free name anywhere on the line -- even as a `-C`
        # value -- satisfied the rule, and the unknown branch was never
        # reached. argparse rejects both of these today; it would not reject a
        # paid subcommand added tomorrow.
        'codepilot -C sessions run-all "fix it"',
        "codepilot sessions run-all",
        "python -m codepilot.cli -C export sessions deploy",
        "python -m codepilot.cli doctor reticulate",
    ],
)
def test_an_unrecognised_subcommand_is_refused_even_beside_a_free_one(command):
    allowed, why = hook.verdict(command)
    assert not allowed, f"allowed a subcommand it cannot classify: {command!r}"
    assert "is not a subcommand this gate knows" in why, why


def test_the_refusal_names_the_token_it_could_not_place():
    """Naming it is the whole value: the reader has to know what to fix."""
    _, why = hook.verdict("codepilot sessions run-all")
    assert "run-all" in why, why
