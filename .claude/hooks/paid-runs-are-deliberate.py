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

Two read-only steps are NOT false positives and are allowed: the runbook's
image list (`bench/STUDY_PLAN.md:200`) and its ledger read (`:234`) are both
`python -c`, both read a local file, and both were refused -- the ledger read
at the exact moment a paid run has just ended and someone needs to know what
it cost. A gate that blocks its own runbook teaches people to route around it,
which costs more than the thing it guards.

The first version of that allowance was per MODULE and named `codepilot.llm`
read-only. It is not. That module holds the `Ledger` the runbook reads and
`LLMClient`, whose `chat()` calls `litellm.acompletion` and whose
`max_total_usd` defaults to `None`, so

    python -c "import asyncio; from codepilot.llm import LLMClient; ..."

was an uncapped paid run with a free verdict -- worse than the false positive
the allowance existed to remove. The allowance is per SYMBOL now
(`FREE_C_SYMBOLS`), and the body is read with `ast.parse` rather than matched,
because a `-c` body is a Python program and the parser is the honest reader of
one. See `_c_is_free` for what free requires.

Known blind spot, narrowed: flags are not told apart from flag VALUES within
an invocation, so `--out '--dry-run'` -- a file literally named `--dry-run` --
reads as a dry run. Distinguishing them in general means knowing which of
argparse's flags take a value, which is a second copy of the parser and would
rot against the first.

That gap was written down here and left, and a later whole-repo review found
it was not contrived at all: `-C`/`--directory` takes a value
(`codepilot/cli.py:327`), so `codepilot -C sessions run "fix it"` read as the
free `sessions` while argparse read `run`, which starts an agent turn. It was
failing in the ALLOWING direction -- the only direction that costs money. So
for `codepilot.cli` it is closed, by NAME rather than by position: any token
equal to a registered subcommand counts as one, and a paid one anywhere in
the invocation refuses. That needs no second parser, and
`test_every_cli_subcommand_the_parser_registers_is_classified` fails if
`cli.py` adds a subcommand the gate has not heard of. For the remaining
targets the gap is unchanged and this is still where it is written down.

The review found two more of the same shape, each allowed by a gate that had
been reviewed and called done. `--arms` is `nargs="+"`, so argparse keeps the
LAST spelling; reading only the first occurrence saw `--arms gold --arms agent
agentless` as free. And a `python -c` body is PYTHON SOURCE: re-tokenising it
as a shell command made the bare module name in `import codepilot` look like
the console script with no subcommand, which is free, and a free verdict meant
the body was never examined.

A third review found three more, one of them the module-wide `-c` allowance
above. The other two: `--arms=agent` is the spelling argparse also accepts and
a test for a token equal to `--arms` does not see it at all, so
`--arms gold --arms=agent` was allowed and the free `--arms=gold` was refused
with a reason about a default it had overridden; and in `_rule_cli` one
recognised free name anywhere on the line short-circuited the
unknown-subcommand branch, so `codepilot sessions run-all` was allowed -- free
today only because argparse rejects that name, and paid the day a paid
subcommand is added. Every one of these is driven in
`tests/test_paid_run_hook.py`. The lesson they share: wherever this gate reads
a command differently from the thing that will actually run it, assume the
disagreement falls on the allowing side, because all of them did.

STILL OPEN
----------
Two holes this gate does not close at all. Both were found by driving it, both
are recorded here instead of fixed, and neither is a reason to call the gate
done:

* `-h`/`--help` as a flag VALUE skips the rule layer entirely, because the
  help check in `verdict` runs before any rule:
  `python -m codepilot.bench.run --arms agent --out -h` is allowed. Moving the
  check inside each rule means each rule deciding what its own flags take,
  which is the second copy of the parser again.
* Python source that reaches the interpreter by any channel other than `-c` is
  not seen. A heredoc (`python - <<EOF`), a pipe (`echo ... | python`), a file
  written first and run after, and `$(echo python) -m ...` are all allowed.
  This one predates the `-c` work and is not narrowed by it: a hook handed one
  command string cannot read a file that does not exist yet, or a process's
  stdin.

This is a gate on the shapes a command usually takes. It is not a sandbox.

Exit 2 blocks the tool call and sends stderr back to the model.
"""

from __future__ import annotations

import ast
import json
import posixpath
import re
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

#: Every subcommand `codepilot/cli.py:361-392` registers. Needed because the
#: gate cannot tell a flag's VALUE from a subcommand by position alone, and
#: `-C`/`--directory` takes one (`codepilot/cli.py:327`). See `_rule_cli`.
CLI_SUBCOMMANDS = frozenset(
    {"run", "chat", "undo", "sessions", "export", "serve", "doctor"}
)

#: What a `python -c` body may import, module path -> the NAMES that may be
#: imported from it. `Ledger` reads a local JSONL file and `sample` is a
#: deterministic slice of a local dataset; they are what the runbook's two
#: read-only `-c` steps use (`bench/STUDY_PLAN.md:200` and `:234`), and the
#: first version of this gate refused both.
#:
#: A module is the wrong unit here. An earlier version of this allowance named
#: `codepilot.llm` as a whole and called it read-only; that module also holds
#: `LLMClient`, whose `chat()` calls `litellm.acompletion` with
#: `max_total_usd` defaulting to `None`. Naming the module allowed a paid run
#: with no spend cap at all. Naming the symbol does not.
FREE_C_SYMBOLS = {
    "codepilot.llm": frozenset({"Ledger"}),
    "codepilot.bench.instances": frozenset({"sample"}),
}

#: Names in a `-c` body that make the rest of it unreadable: they can reach a
#: module without naming it, or run source this gate never sees. Any of them
#: refuses the body, which is the only honest answer -- the gate cannot say
#: what `getattr(m, name)` resolves to, so it must not say it is free.
OPAQUE_C_NAMES = frozenset(
    {
        "__import__",
        "compile",
        "eval",
        "exec",
        "getattr",
        "globals",
        "importlib",
        "locals",
        "os",
        "setattr",
        "subprocess",
        "vars",
    }
)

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
    if any(token == "--arms" or token.startswith("--arms=") for token in args):
        # EVERY occurrence, not just the first, and BOTH spellings. `--arms`
        # is `nargs="+"`, so argparse keeps the LAST spelling, and reading
        # only the first let `--arms gold --arms agent agentless` through as
        # free: the gate saw {gold}, argparse ran {agent, agentless}.
        # argparse also accepts `--arms=agent`, and a test for a token
        # literally equal to `--arms` does not see that at all. It missed
        # `--arms gold --arms=agent`, which is paid, and refused
        # `--arms=gold`, which is free, with a reason about a default that
        # command had overridden. Taking the union of both spellings blocks
        # whichever way argparse resolves a repeat, which is the point: the
        # gate must not need to agree with the parser to be safe.
        arms = set()
        for i, token in enumerate(args):
            rest = args[i + 1 :]
            if token.startswith("--arms="):
                arms.add(token.split("=", 1)[1])
            elif token != "--arms":
                continue
            for value in rest:
                if value.startswith("-"):
                    break
                arms.add(value)
        if arms:
            paid = sorted(arms - FREE_BENCH_ARMS)
            if not paid:
                return True, f"arms {sorted(arms)} never reach a model"
            return False, f"arms {paid} call a model and there is no --dry-run"
        return False, (
            "--arms was given with no value, so which arms would run cannot "
            "be read"
        )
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
    """Free or not by subcommand -- found by NAME, never by position.

    The first version took the first token that did not start with `-`, which
    is the subcommand only when no flag before it took a value. `-C` does
    (`codepilot/cli.py:327`), so `codepilot -C sessions run "fix it"` read as
    `sessions` -- free -- while argparse read `-C=sessions` and `run`, which
    starts an agent turn. That is the gate's documented flag-versus-value
    blind spot failing in the ALLOWING direction, which is the direction that
    costs money, so it is closed here rather than written down.

    Closing it by name needs no second copy of the parser: any token equal to
    a registered subcommand is treated as one, and if any of them can bill the
    run is refused.

    A name the gate has never heard of refuses too, and that check must not
    sit behind the recognised ones. It did: one recognised free name anywhere
    on the line satisfied the rule and the unknown branch was never reached,
    so `codepilot -C sessions run-all "fix it"` and `codepilot sessions
    run-all` were both allowed. Neither costs money today, because argparse
    rejects both names -- but the gate was allowing a subcommand it could not
    classify, and that becomes a paid run the first time a paid subcommand is
    added. An unrecognised subcommand is exactly the case where the gate does
    not know what it is being asked to allow, so it refuses and names it.

    The one token AFTER a flag is still given the benefit of the doubt,
    because that is where a flag's VALUE lives and this gate cannot tell a
    value from a word: `serve --port 8000` has to keep working. What the rest
    costs is a false positive on a subcommand's own positional argument --
    `codepilot export <session-id>` and `codepilot sessions list` are refused
    now, though neither can bill. That is one retry, and it buys refusing a
    name the gate cannot place.
    """
    named = [a for a in args if not a.startswith("-") and a in CLI_SUBCOMMANDS]
    paid = sorted(set(named) - FREE_CLI_SUBCOMMANDS)
    if paid:
        return False, f"`{paid[0]}` starts an agent turn against a real model"
    for i, token in enumerate(args):
        if token.startswith("-"):
            continue
        if i > 0 and args[i - 1].startswith("-"):
            continue  # could be that flag's value; see the docstring
        if token not in CLI_SUBCOMMANDS:
            return False, f"`{token}` is not a subcommand this gate knows"
    if named:
        if "doctor" in named and "--live" in args:
            return False, "doctor --live makes a real request"
        return True, f"{sorted(set(named))} cannot bill"
    return True, "no subcommand, so nothing runs"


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


def _program_before(tokens: list[str], i: int) -> str | None:
    """The program whose flag `tokens[i]` is: the first token of its command."""
    program = None
    j = i - 1
    while j >= 0 and tokens[j] not in SEPARATORS:
        program = tokens[j]
        j -= 1
    return program


def _c_is_free(nested: str) -> bool:
    """True when this `-c` body imports only names that cannot bill.

    `python -c` carries Python, not a shell command, so there is no
    interpreter token and no `-m` for the gate to find. Treating all of it as
    paid was safe and wrong: the runbook's image list
    (`bench/STUDY_PLAN.md:200`) and its ledger read (`:234`) are both
    `python -c`, both read a local file and neither can bill, and both were
    refused -- the second one at the exact moment a paid run has just ended
    and someone needs to know what it cost.

    The allowance is by SYMBOL, not by module. By module it was wrong in the
    expensive direction: `codepilot.llm` holds the ledger the runbook reads
    AND `LLMClient`, which bills and whose `max_total_usd` defaults to `None`,
    so naming the module waved through an uncapped paid run.
    `FREE_C_SYMBOLS` says which names each module may give up.

    A `-c` body is a Python program, so it is read with `ast.parse` rather
    than matched. The parser is the honest reader of one, and it makes
    `exec`, `__import__` and the rest visible as what they are. Nothing here
    executes the body. Free requires ALL of:

    * the body parses as Python -- if it does not, what would run is unknown;
    * every `from X import ...` of a `codepilot` module names a module in
      `FREE_C_SYMBOLS` and takes only names that module is allowed to give;
    * no plain `import codepilot...`, which binds the whole module and says
      nothing about what is reached through it;
    * no bare `codepilot` name, and no `codepilot` path outside those two
      modules anywhere in the text, including inside a string;
    * none of `OPAQUE_C_NAMES`.
    """
    try:
        tree = ast.parse(nested)
    except (SyntaxError, ValueError):
        # Not a Python program on its own, so there is nothing to read. The
        # caller has already seen `codepilot` in it.
        return False

    # Every textual `codepilot` path has to be one of the allowed modules.
    # This catches a path that never reaches an import node -- a string handed
    # to something else, or an attribute walk -- without having to model where
    # it goes.
    paths = set(re.findall(r"codepilot(?:\.[A-Za-z_][A-Za-z0-9_]*)*", nested))
    if not paths or any(path not in FREE_C_SYMBOLS for path in paths):
        return False

    imported = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            # `import codepilot.llm` binds the module itself; what is then
            # reached through it is an attribute access this gate cannot
            # follow.
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root == "codepilot" or root in OPAQUE_C_NAMES:
                    return False
            continue
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:  # a relative import resolves against the cwd
                return False
            if module.split(".")[0] != "codepilot":
                if module.split(".")[0] in OPAQUE_C_NAMES:
                    return False
                continue
            allowed = FREE_C_SYMBOLS.get(module)
            if allowed is None:
                return False
            # `import *` arrives as the name "*" and is in no set.
            if any(alias.name not in allowed for alias in node.names):
                return False
            imported = True
            continue
        if isinstance(node, ast.Name) and (
            node.id == "codepilot" or node.id in OPAQUE_C_NAMES
        ):
            return False

    # Something has to have been imported from a named module; a body that
    # only mentions `codepilot` in passing has established nothing.
    return imported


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
                # WHOSE flag this is decides what the body IS. `bash -c` takes
                # a shell command, so recursing finds the real invocation.
                # `python -c` takes PYTHON SOURCE, and recursing into it read
                # the bare module name in `import codepilot; ...` as the
                # `codepilot` console script with no subcommand -- free -- and
                # so waved through a body that then called a billing module.
                # Source is never re-tokenised as a shell command now.
                if not _is_interpreter(_program_before(tokens, i) or ""):
                    try:
                        for found in _invocations(_tokenise(nested), depth + 1):
                            produced = True
                            yield found
                    except ValueError:
                        yield ("a nested command", None, [])
                        produced = True
                if not produced and _c_is_free(nested):
                    # Read-only, and named in full. See `_c_is_free`.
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

        # Command position only: the first token, or the first after a
        # separator. Anywhere else a token reading `codepilot` is an argument
        # or a module name, not the installed console script.
        at_command_position = i == 0 or tokens[i - 1] in SEPARATORS
        if at_command_position and _basename(token) in CONSOLE_SCRIPTS:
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
