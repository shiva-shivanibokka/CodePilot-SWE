#!/usr/bin/env python3
"""PreToolUse: a run that spends real money has to be asked for.

This repository tells two other repositories to *enforce the rule in code*
(`docs/working-with-ai-tools.md`, closing section) and then left its own most
expensive rule to a prompt. `.claude/skills/spend-money/SKILL.md` is thorough,
and a skill is still only read when a model recognises the situation -- and the
situation here is a command that looks ordinary:

    python -m codepilot.bench.run --sample 20 --arms agent agentless --dry-run
    python -m codepilot.bench.run --sample 20 --arms agent agentless

The second spends up to twenty dollars. `--arms` DEFAULTS to the paid arms
(`codepilot/bench/run.py:194`), so even dropping that flag bills. There is no
typo that turns a paid run into a free one; every typo runs the other way, and
the expensive command is the shorter one.

`codepilot.bench.suite.runner` is worse: `--arms` defaults to `["loop"]` and
`--max-total-usd` defaults to 5.00
(`codepilot/bench/suite/runner.py:357,366`), so it bills with no flags at all.

WHY TOKENS, NOT A REGEX
-----------------------
The first version matched the module path with a regex and was wrong in both
directions. It blocked `grep -rn codepilot.bench.run docs/`, because a string
that mentions a command looked like the command. And it missed
`.venv/Scripts/python.exe -m codepilot.bench.run`, which is how this project's
own interpreter is invoked on Windows -- the leading path and the `.exe` each
broke the pattern on their own. It also missed `python -X utf8 -m ...`,
`python -mcodepilot.bench.run`, and `bash -c "python -m ..."`.

Tokenising alone was not enough either: `shlex.split` does not break on shell
operators, so `cd /repo;python -m codepilot.bench.run` kept `/repo;python` as
one token and sailed through. Four spellings escaped that way. The lexer now
runs with `punctuation_chars=True`.

So: the command is tokenised, an interpreter is recognised by the basename of
its token however it is spelled, quoted or pathed, and each invocation's flags
are read from ITS OWN token slice. That last part matters -- the first version
looked for `--dry-run` and `-h` anywhere in the line, so piping a live run into
`grep -h` read as "asking for help".

ONE RULE PER ENTRY POINT
------------------------
They do not share a safe form. `bench.run` has three free shapes,
`suite.runner` has one, `cli` is free or not by subcommand, and
`integrations.github.solve` has no dry run at all. The first version applied
`bench.run`'s rule to every target, so `python -m codepilot.cli sessions` was
refused with the reason "--arms defaults to agent and agentless" -- naming a
flag that module does not have.

WHAT THIS IS AND IS NOT
-----------------------
The gate REFUSES rather than warns. Refusing a run that was fine costs one
retry and the person sees it happen; letting a paid run through costs money and
is silent until the bill. Those are not comparable, so it fails closed: if it
finds a billing entry point and cannot work out whether the run is free, it
blocks.

It is NOT a claim about the provider's bill. The caps in
`codepilot/bench/run.py` and the ledger do that work; the skill documents where
each one binds.

**It cannot tell a human from a model.** `SPEND_APPROVED=1` is matched in the
command string, and anything a model can read it can type -- `CLAUDE.md`
documents the marker, so hiding it from the refusal message would be theatre.
What the gate buys is that a paid run becomes explicit, named and visible
instead of an accident nobody chose. That is worth having, and it is less than
"a human approved", which an earlier draft of this docstring claimed.

Known false positive, kept on purpose: `echo python -m codepilot.bench.run` is
blocked, because telling a command from the same words passed as an argument
needs a shell. A blocked `echo` costs one retry; a missed paid run costs money.

Known blind spot, stated rather than papered over: flags are not told apart
from flag VALUES within an invocation, so
`--out '--dry-run'` -- a file literally named `--dry-run` -- reads as a dry
run. Distinguishing them means knowing which of argparse's flags take a value,
which is a second copy of the parser and would rot against the first. The
shape is contrived; the gap is real and this is where it is written down.

Exit 2 blocks the tool call and sends stderr back to the model.
"""

from __future__ import annotations

import json
import posixpath
import shlex
import sys

#: Typed by whoever decided to spend. See the docstring for what it does and
#: does not establish.
OVERRIDE = "SPEND_APPROVED=1"

#: `--arms` values that never reach a model: `gold` submits the instance's own
#: patch and `empty` submits nothing (`codepilot/bench/run.py:44,156`). The
#: runbook's harness check uses exactly these, which is why it is free.
FREE_BENCH_ARMS = frozenset({"gold", "empty"})

#: `codepilot.cli` subcommands that cannot bill. `doctor` and `serve` are the
#: two the CLI itself exempts from needing an API key
#: (`codepilot/cli.py:415`).
FREE_CLI_SUBCOMMANDS = frozenset({"undo", "sessions", "export", "serve", "doctor"})

#: Shell tokens that end one command and begin another.
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "(", ")"})

#: Flags whose next token is a whole nested command.
NESTING_FLAGS = frozenset({"-c", "-lc", "-ic"})


def _tokenise(command: str) -> list[str]:
    """Tokens, with shell operators as tokens of their own.

    `shlex.split` does NOT break on `;`, `&&`, `|` or parentheses, so
    `cd /repo;python -m codepilot.bench.run` tokenised as
    `['cd', '/repo;python', ...]` and `/repo;python` is not an interpreter.
    Four spellings escaped the gate that way -- `;python`, `&&python`,
    `|python`, `(python` -- each of which a shell runs happily. Tokenising
    fixed the spelling with a space and left the ones without.

    `punctuation_chars=True` is shlex's own mode for this and splits on
    `();<>|&`.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def _basename(token: str) -> str:
    """The program name, however the token spells the path."""
    cleaned = token.strip("'\"").replace("\\", "/")
    name = posixpath.basename(cleaned).lower()
    if name.endswith(".exe"):
        name = name[: -len(".exe")]
    return name


def _is_interpreter(token: str) -> bool:
    name = _basename(token)
    if name in {"py", "pypy", "pypy3"}:
        return True
    if not name.startswith("python"):
        return False
    rest = name[len("python") :]
    return rest == "" or all(c.isdigit() or c == "." for c in rest)


def _module_of(tokens: list[str], start: int) -> tuple[str | None, int]:
    """The `-m` module of this invocation, and where its arguments begin.

    Handles `-m mod` and `-mmod`, and steps over interpreter flags on the way
    (`-I`, `-X utf8`, `-W ignore`) without assuming their shape.
    """
    i = start
    while i < len(tokens):
        token = tokens[i]
        if token in SEPARATORS:
            return None, i
        if token == "-m":
            if i + 1 < len(tokens):
                return tokens[i + 1].strip("'\""), i + 2
            return None, i + 1
        if token.startswith("-m") and len(token) > 2:
            return token[2:].strip("'\""), i + 1
        i += 1
    return None, i


def _slice_to_separator(tokens: list[str], start: int) -> list[str]:
    out: list[str] = []
    for token in tokens[start:]:
        if token in SEPARATORS:
            break
        out.append(token)
    return out


# ── per-target rules ────────────────────────────────────────────────────────


def _rule_bench_run(args: list[str]) -> tuple[bool, str]:
    if "--break-stale-lock" in args:
        # Releases a lock and returns before any model check
        # (`codepilot/bench/run.py:230-236`). It is also runbook step 7,
        # reached when a paid run has already died -- the worst possible
        # moment to be refused by a gate about spending.
        return True, "--break-stale-lock releases a lock and exits, free"
    if "--dry-run" in args:
        return True, "--dry-run is present"
    if "--arms" in args:
        arms = set()
        for token in args[args.index("--arms") + 1 :]:
            if token.startswith("-"):
                break
            arms.add(token)
        if arms:
            paid = sorted(arms - FREE_BENCH_ARMS)
            if not paid:
                return True, f"arms {sorted(arms)} never reach a model"
            return False, f"arms {paid} call a model and there is no --dry-run"
    return False, (
        "no --dry-run, and --arms defaults to agent and agentless, both of "
        "which call a model"
    )


def _rule_suite_runner(args: list[str]) -> tuple[bool, str]:
    if "--dry-run" in args:
        return True, "--dry-run is present"
    return False, (
        "no --dry-run. --arms defaults to loop and --max-total-usd defaults to "
        "5.00, so this bills with no flags at all"
    )


def _rule_cli(args: list[str]) -> tuple[bool, str]:
    subcommand = next((a for a in args if not a.startswith("-")), None)
    if subcommand is None:
        return True, "no subcommand, so nothing runs"
    if subcommand in FREE_CLI_SUBCOMMANDS:
        if subcommand == "doctor" and "--live" in args:
            return False, "doctor --live makes a real request"
        return True, f"`{subcommand}` cannot bill"
    return False, f"`{subcommand}` starts an agent turn against a real model"


def _rule_never_free(args: list[str]) -> tuple[bool, str]:
    return False, "this entry point has no free mode; it runs against a real model"


#: module path -> rule, matched exactly, so `codepilot.bench.run` does not
#: stand in for `codepilot.bench.suite.runner`.
TARGETS = {
    "codepilot.bench.run": _rule_bench_run,
    "codepilot.bench.suite.runner": _rule_suite_runner,
    "codepilot.cli": _rule_cli,
    "codepilot.integrations.github.solve": _rule_never_free,
    "codepilot.webui": _rule_never_free,
    "codepilot.server": _rule_never_free,
    "codepilot.mcp": _rule_never_free,
}

#: `pyproject.toml` declares `[project.scripts] codepilot = "codepilot.cli:main"`,
#: so an installed console script reaches the CLI with no `-m` for the gate to
#: see. Not installed in this checkout; one `pip install -e .` makes it live,
#: which is not a thing to find out afterwards.
CONSOLE_SCRIPTS = {"codepilot": _rule_cli}


def _invocations(tokens: list[str], depth: int = 0):
    """Yield (name, rule, that invocation's own argument tokens).

    Recurses into `bash -c "..."` and `python -c "..."`, where the whole inner
    command arrives as one token.
    """
    if depth > 3:
        return
    i = 0
    while i < len(tokens):
        token = tokens[i]

        if token in NESTING_FLAGS and i + 1 < len(tokens):
            nested = tokens[i + 1]
            if "codepilot" in nested:
                produced = False
                try:
                    for found in _invocations(_tokenise(nested), depth + 1):
                        produced = True
                        yield found
                except ValueError:
                    yield ("a nested command", None, [])
                    produced = True
                if not produced:
                    # `python -c "from codepilot.bench.run import main; main()"`
                    # carries Python, not a shell command, so there is no
                    # interpreter token and no `-m` to find. Nothing here can
                    # establish that such a call is free, and arbitrary code
                    # that imports a billing module is exactly the shape a
                    # gate must not wave through.
                    named = next(
                        (m for m in TARGETS if m in nested),
                        "a codepilot module",
                    )
                    yield (f"{named} (inside -c)", _rule_never_free, [])
            i += 2
            continue

        if _is_interpreter(token):
            module, args_start = _module_of(tokens, i + 1)
            if module is not None:
                rule = TARGETS.get(module)
                if rule is not None:
                    yield (module, rule, _slice_to_separator(tokens, args_start))
            i += 1
            continue

        if _basename(token) in CONSOLE_SCRIPTS:
            yield (
                _basename(token),
                CONSOLE_SCRIPTS[_basename(token)],
                _slice_to_separator(tokens, i + 1),
            )

        i += 1


def verdict(command: str) -> tuple[bool, str]:
    """(allowed, why). Pure, so the tests can drive it directly."""
    if not command or not command.strip():
        return True, "nothing to check"

    # Cheap reject before tokenising: no billing name, nothing to gate.
    if "codepilot" not in command:
        return True, "names no entry point that can bill"

    if OVERRIDE in command:
        return True, f"{OVERRIDE} was typed deliberately"

    try:
        tokens = _tokenise(command)
    except ValueError:
        return False, (
            "this command names an entry point that can spend money and could "
            "not be parsed (unbalanced quote), so whether it is free cannot be "
            "established"
        )

    allowed_reasons: list[str] = []
    for name, rule, args in _invocations(tokens):
        if rule is None:
            return False, f"{name} could not be read, so it is treated as paid"
        if "--help" in args or "-h" in args:
            continue  # asking THIS invocation for help, not running it
        ok, why = rule(args)
        if not ok:
            return False, f"`{name}`: {why}"
        allowed_reasons.append(f"`{name}`: {why}")

    if allowed_reasons:
        return True, "; ".join(allowed_reasons)
    return True, "does not invoke an entry point that can bill"


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError, OSError):
        # Cannot see the command at all. Blocking every Bash call on a
        # malformed payload would be worse than the thing guarded against, and
        # a malformed payload is a harness fault, not a spend.
        return 0
    if not isinstance(payload, dict):
        return 0
    if payload.get("tool_name") not in (None, "Bash"):
        return 0

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    command = tool_input.get("command")
    if not isinstance(command, str):
        return 0

    allowed, why = verdict(command)
    if allowed:
        return 0

    sys.stderr.write(
        "Blocked: this would spend real money.\n\n"
        f"Why: {why}.\n\n"
        "Before a paid run, the runbook in bench/STUDY_PLAN.md asks for the\n"
        "harness check and both dry runs first. A dry run refuses a design\n"
        "that would exceed a cap, which is much cheaper to find out now:\n\n"
        "  add --dry-run to this command and read what it says\n\n"
        "If the dry runs passed and this run is meant to spend, whoever is\n"
        f"paying can prefix it with {OVERRIDE}. Ask them first: this gate\n"
        "cannot tell who typed it, so the marker records a decision rather\n"
        "than granting a permission you can give yourself.\n\n"
        "PROJECT_MAX_USD is $20 and the main run is sized to reach it. Read\n"
        ".claude/skills/spend-money/SKILL.md for what the caps do and do not\n"
        "cover -- Budget is post-hoc, so one attempt can overshoot --max-cost\n"
        "by up to two billed calls.\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
