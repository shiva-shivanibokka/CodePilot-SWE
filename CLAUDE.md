# Working on CodePilot-SWE with Claude Code

**Read `CODEPILOT.md` first.** The project's rules live there in one copy — how
numbers may be reported, what the safety gates are for, what looks like wrong
code but is not, and how work is split and reviewed. That file is this repo's
own agent format: `codepilot/cli.py` loads it into the cached prefix. It is the
single source and it is not restated here. This file covers only what is
specific to working in Claude Code: what to run, and what has bitten people.

## Commands

```
ruff check .
pytest -q
python -m codepilot.doctor
```

That is CI's `test` job, in that order, on Ubuntu and Windows across Python
3.11 and 3.12. CI also runs a fixtures dry-run
(`python -m codepilot.bench.suite.runner --dry-run`) and builds two Docker
images — neither of which these three commands reproduce, so a green local run
is not a green CI run.

Windows is in the matrix on purpose: the sandbox spawns processes and the
renderer prints non-ASCII, and both have broken on Windows alone. If you are
working on this checkout, you are on the awkward platform, which is useful.

`doctor` checks the wiring without spending anything on API calls — the live
checks are gated off by default. It earned its place in CI by catching two
things the unit tests missed at the time: a pytest parser that read every `-q`
run as zero passed, and an undo that staged what it restored. Both now have
unit tests (`tests/test_pytest_parse.py`, `tests/test_workspace.py`), and
`doctor`'s own workspace check never inspects the index — so for a staging
regression today it is the unit test that catches it, not `doctor`. Run
`doctor` anyway; just do not rely on it for that one.

## Use the project venv, not the base interpreter

There is a `.venv/` in this checkout with `requirements.txt` installed, plus
`ruff` pinned to the version CI uses — `ruff` is *not* in `requirements.txt`,
CI installs it separately, so a venv built from requirements alone cannot run
the lint step. Run the three commands through `.venv/Scripts/python.exe -m ...`
on Windows.

Why it matters, if you ever run against a bare interpreter instead: four
modules then fail at *collection* rather than as failures — `test_llm`,
`test_runbook`, `test_spend_controls`, `test_github_integration`, on `litellm`
and `github` (PyGithub) — and pytest interrupts the whole run on a collection
error, so you get no result rather than a falsely green one. Ignore those four
and eight more still fail, in `test_pricing` and `test_bench_e2e`, on the same
missing `litellm` reached from the test bodies — some by importing it there,
the rest through the library's own lazy import, a child interpreter, and a
package-metadata lookup. Red tests in exactly those
places mean a missing dependency, not a broken repo, and they cover much of
the spend and provider surface, which is the part you least want to skip.

## The two arms, and why they are the interesting part

The repo runs the same agent two ways and compares them. This is the thing
most worth showing and the least discoverable, because nothing outside
`codepilot/agent/pipeline.py`'s own docstring said so until now.

* **Arm A, `agent/loop.py`** — a free-running loop. It gets the whole tool set
  and decides for itself what to do next.
* **Arm B, `agent/pipeline.py`** — a LangGraph state machine:
  plan -> code -> test -> (debug) -> review, where the *phase* decides which
  tools exist. `PHASE_TOOLS` gives `code` five tools and `debug` four;
  `MAX_PHASE_STEPS` caps tool calls within a phase; `MAX_DEBUG_ROUNDS` and
  `MAX_REVIEWS` cap the loops.

Both share the client, tools, sandbox, workspace, permissions, context and
event stream. **The control flow is the only difference**, which is the whole
point: any other divergence and the eval would be comparing two agents rather
than two ways of sequencing one.

**Each phase runs in its own conversation.** `_converse` builds a private
`Conversation`, so a phase's tool chatter never crowds the shared history, and
only the phase's *conclusion* is carried forward. That is the handoff: a
summary crosses the boundary, not a transcript.

One deliberate exception, and it is the kind that gets "cleaned up" by mistake:
each phase accumulates its usage onto the SHARED conversation
(`rt.convo.usage = rt.convo.usage + reply.usage`) even though it talks through
its own. `cache_report()` reads `convo.usage`, and without that line the
pipeline reports a cache hit rate of zero it never measured. Removing it looks
like removing a leak between isolated phases. It is not.

## Things worth knowing before changing them

* **The committed study has no `compactions` field, and that is correct.**
  `Spend.compactions` accumulates from `Conversation.compactions`
  (`harness.py:249`) and is written into every result row (`:422`), and the
  counter is live -- a real `compact()` takes it to 1 and a second call with
  nothing left to compact leaves it there. But it was added on 2026-12-28,
  nearly three months after `bench/results/haiku-study/` was run, so those rows
  predate the instrument and simply do not carry the key. Re-run the study and
  the field appears; nothing was lost and no published figure depends on it.
  Said here because a field materialising out of nowhere between two runs of
  the same command is exactly what looks like a bug.

* **Compaction is tuned against the prompt bound, not against the cache.**
  Compaction has to sit below `--max-prompt-tokens` or the agent can never
  compact at all — the study set 35,000 under a 50,000 bound. The CLI default
  in `codepilot/context.py` and the bench default in `codepilot/bench/harness.py`
  are different numbers; check which path you are changing.
* **There are two cache breakpoints, not one.** One sits on the last system
  block; the other is rolling, put on the latest message by
  `mark_latest_for_cache` in `codepilot/llm.py` for Anthropic only, because on
  a small system prefix that rolling one is where the caching actually comes
  from. Compaction leaves the system prefix verbatim, so it cannot invalidate
  the system breakpoint — but it rewrites the message prefix, so it does
  invalidate the rolling one. `Conversation.compact`'s docstring says "the
  cache survives", which is true only of the system half.
* **Use `Conversation.cache_report()`** rather than reading one response's token
  counts. An invalidated prefix costs several times more and reports nothing,
  so zero cache hits is not by itself evidence of anything.
* **`-q` output parsing** has been wrong before, reading every `-q` run as zero
  passed. If you touch `codepilot/sandbox/pytest_parse.py`, test it against
  real `-q` output from this machine, not a hand-written sample.
* **Stage named paths, not `git add -A`.** The *default* `--out` and the
  response cache are gitignored, and bench checkouts are made under the OS temp
  directory rather than in the tree — but a run written to a named path under
  `bench/results/` is tracked on purpose, which is how the committed studies
  got there. So the hazard is the reverse of the usual one: it is not that
  `-A` sweeps up junk, it is that results are meant to be committed
  deliberately, one study at a time.

## The one rule that is not a document

`.claude/skills/spend-money/SKILL.md` is the procedure before anything here
calls a paid model. It is thorough and it is still only a document: a skill is
read when a model recognises the situation, and the situation here is a command
that looks ordinary.

`.claude/hooks/paid-runs-are-deliberate.py` is the enforcement. It blocks a Bash
command that would start a paid run, with one rule per entry point, because
they do not share a safe form:

| entry point | free when |
|---|---|
| `codepilot.bench.run` | `--dry-run`, or `--arms` only `gold`/`empty`, or `--break-stale-lock` |
| `codepilot.bench.suite.runner` | `--dry-run` only |
| `codepilot.cli`, and the `codepilot` console script | `undo`, `sessions`, `export`, `serve`, `doctor` (not `doctor --live`) |
| `python -c "..."` | the body parses as Python and takes only `Ledger` from `codepilot.llm` or `sample` from `codepilot.bench.instances` — any other `codepilot` path, a plain `import codepilot…`, or `eval`/`exec`/`importlib`/`getattr` refuses it |
| `integrations.github.solve`, `webui`, `server`, `mcp` | never |

`--arms` defaults to `agent agentless` (`codepilot/bench/run.py:194`) and both
call a model, so a bare `python -m codepilot.bench.run --sample 20` bills — the
expensive command is the shorter one, and no typo makes a paid run free.
`codepilot.bench.suite.runner` is worse: `--arms` defaults to `["loop"]` and
`--max-total-usd` to `5.00`, so it bills with no flags at all.

If you are deliberately spending, prefix it:

```bash
SPEND_APPROVED=1 python -m codepilot.bench.run ...   # after the dry run passed
```

The gate refuses rather than warns, and fails closed on a command it cannot
parse. It matches an interpreter by basename, so a path, a `.exe`, quoting,
`-X`/`-W` flags, `-mmodule`, `bash -c` and shell operators with no surrounding
space are all covered — every one of which escaped the first version.

**Three more escaped the second version**, and they share a shape worth
knowing: each was a place where the gate read the command differently from the
thing that would actually run it, and every disagreement fell on the allowing
side.

* `--arms` is `nargs="+"`, so argparse keeps the **last** spelling. The gate
  read the first, so `--arms gold --arms agent agentless` looked free.
* `-C`/`--directory` takes a value (`codepilot/cli.py:327`), so the first
  token that is not a flag is that **value**, not the subcommand.
  `codepilot -C sessions run "fix it"` read as `sessions`. The subcommand is
  now found by name against `CLI_SUBCOMMANDS`, which a test keeps in step with
  `cli.py`'s subparsers.
* A `python -c` body is **Python source**, not a shell command. Re-tokenising
  it made the bare module name in `import codepilot` look like the console
  script with no subcommand — free — and a free verdict meant the body was
  never looked at.

**A fourth came out of the third one's fix.** That `-c` allowance was written
per MODULE, and the commit that added it called `codepilot.llm` a read-only
module. It is not: it holds the ledger the runbook reads *and* `LLMClient`,
which bills, with `max_total_usd` defaulting to `None`. So

```bash
python -c "import asyncio; from codepilot.llm import LLMClient; asyncio.run(LLMClient().chat([...]))"
```

was a paid run with no spend cap on it and a free verdict — strictly worse
than the false positive the allowance was added to remove. It is per SYMBOL
now, and the body is read with `ast.parse` instead of matched, because a `-c`
body is a Python program and the parser is the honest reader of one.

Two smaller ones came with it. `--arms=agent` — the equals spelling argparse
also accepts — was not read at all, which missed `--arms gold --arms=agent`
and refused the free `--arms=gold` while naming a default that command had
overridden. And one recognised free subcommand anywhere on the line
short-circuited the unknown-subcommand check, so `codepilot sessions run-all`
was allowed; argparse rejects that name today, which is the only reason it
cost nothing.

If you change this gate, the question to ask is not "is this rule right" but
"where could this disagree with argparse or with Python, and which way does
that fall". Three rounds of that question have fallen the same way every time.

**It cannot tell you from a model.** The override is matched in the command
string and this file documents it, so anything that reads this can type it.
What the gate buys is that a paid run is explicit and visible rather than an
accident. That is worth having and it is less than approval.

Read `docs/working-with-ai-tools.md` for what three reviews found in this gate
after it was called done, and for the false positives it keeps on purpose:
`echo python -m codepilot.bench.run` is blocked, and so is
`codepilot export <session-id>`, because a subcommand's own positional
argument cannot be told from a subcommand the gate has never heard of.

Three gaps are open. The gate is not complete and should not be read as a
sandbox:

* Flags are not told apart from flag **values**, so `--out '--dry-run'` — a
  file literally named `--dry-run` — reads as a dry run. Telling them apart in
  general means knowing which flags take a value, which is a second copy of
  the parser and would rot against the first. For `codepilot.cli` the part
  that was costing money is closed; what is left there is that the one token
  after a flag gets the benefit of the doubt.
* `-h`/`--help` as a flag **value** skips the rules entirely, because the help
  check runs before them. `python -m codepilot.bench.run --arms agent --out -h`
  is allowed. Moving that check into each rule means each rule deciding what
  its own flags take, which is the second parser again.
* Python source that reaches the interpreter by any channel other than `-c` is
  not seen at all. A heredoc (`python - <<EOF`), a pipe (`echo … | python`), a
  file written first and run after, and `$(echo python) -m …` are all allowed.
  This one predates the `-c` work and is not narrowed by it: a hook that sees
  one command string cannot read a file that does not exist yet, or a
  process's stdin.

`tests/test_paid_run_hook.py` reads the runbook's commands out of
`bench/STUDY_PLAN.md` and drives each through the gate, and was checked to fail
when the gate is disabled.

This repository tells two other repositories to enforce the rule in code. It did
not do that for its own most expensive rule until this hook existed.

## Review

Adversarial review after each component, as `CODEPILOT.md` sets out. The part
specific to working here: check a claim against the file it cites, not against
the commit message that introduced it. This project has already had published
figures restated from analysis instead of re-derived from the artefacts. An
outside audit checked the write-up against the committed JSONL and confirmed
four: a spend total that three documents agreed on and the result rows did not
add up to, a miscounted step ceiling, an inverted failure split, and an
undisclosed baseline that submitted nothing at all on four of its ten
instances. Before that, a test count where the decision log
and the README had drifted apart and neither was current.
`docs/MERGE_DECISIONS.md` records both episodes. Re-derive from the
results file.
