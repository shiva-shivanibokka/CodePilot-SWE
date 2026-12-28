# Project instructions

CodePilot-SWE is two things that have to stay honest about each other: a coding
agent that edits real git repositories, and a benchmark that asks whether that
kind of agent beats a fixed, tool-free pipeline on real GitHub issues. The
second one judges the first. That is the whole reason this file is strict.

**Where this file is loaded.** Only the `codepilot` CLI loads it:
`codepilot/cli.py` reads it from the workspace root and passes it to
`Conversation`, which puts it in the cached prefix behind the system prompt and
carries the system cache breakpoint on it (`Conversation.system_blocks`). The
hosted server, the web UI, the benchmark, the task-suite runner and the GitHub
integration all run with no project instructions, so none of this reaches them
— the agent arm builds its conversation without them, and the agentless arm
builds no conversation at all. The rules below still bind anyone editing those
paths; they are simply not in those paths' prompts.

Two consequences of sitting in a cached prefix, both deliberate:

* Nothing volatile goes in here. No test counts, no result numbers, no dates,
  no "currently N instances". One changed byte invalidates the cache for every
  turn after it, and a count written here is a count that goes stale silently.
  Numbers live in `README.md` and `bench/results/`, next to the run that
  produced them.
* Keep it short, and do not pad it either. A prefix under the model's minimum
  silently is not cached at all, and an uncached prefix costs several times
  what a cached one does; `codepilot/context.py` records what was measured.

## The rules that are not up for negotiation

**Numbers.** State N, the date and the model beside every number. Report
run-to-run variance before claiming a gap. Never average a failed or errored
run in as a result — exclude provider outages and count them separately. Link
the raw results file from every published claim. A number nobody can trace back
to a file in `bench/results/` does not go in a document.

**Never state a result this repo did not measure.** Not from the leaderboard,
not from a paper, not from memory. Where grading ran locally rather than in the
official per-instance image, say so wherever the number appears — the two are
not comparable, and each results row records which backend ran.

**Significance.** Say what the sample can support and no more. A direction is a
direction; it is not a significant result. Where an exact test and a bootstrap
interval disagree, the exact test governs.

**The arms stay comparable.** Both arms share one harness, one selection rule,
one grader, one prompt base and one caching rule. Where an arm needs
something the other does not, that asymmetry is justified and reported as a
caveat before the result, not discovered afterwards — as the retry on a reply
cut off mid-JSON is, which only the agentless arm needs. An advantage that
comes from one arm having better plumbing is a bug in the study, not a finding.

**The safety gates are the product, not scaffolding.** Checkpointing to
`refs/codepilot/<session>/<n>`, read-before-write, path containment including
symlinks, the permission denylist that is refused even under auto-approve, the
budget caps, and tool failures returning `is_error: true` instead of raising.
Do not relax one to make a test pass or a run finish. A tool refusal is a
result the model recovers from; that is the design.

Separately, and for a different reason: the grader drops test files, `conftest`
and pytest config from the graded diff. That one is not about protecting a
user's repository — it stops the benchmark being gamed by editing the tests
that judge it. Do not widen what the graded diff accepts.

## How work is done here

Split a task into components and build one at a time. After each component,
run an adversarial review of it — fresh eyes, trying to prove the thing wrong,
not to admire it. A review that finds nothing on the first component of a large
change has usually not been done properly.

Reproduce a bug before fixing it, and keep the reproduction as a test. The
decision log in `docs/MERGE_DECISIONS.md` is written that way wherever an
entry fixes a bug — several say so in the title, and the entries that record a
review state how each hole it found was confirmed before anything changed: by a
failing test where the hole was in code, by recomputation where it was in a
published number. Several entries go further and record a first attempt that
failed, and why.

A test that cannot fail is decoration. When a test is added to cover a fix,
break the fix on purpose and confirm that test, and ideally only that test,
fails.

## Things that look like wrong code and are not

* `codepilot/bench/swebench_compat.py` is an import shim, not a second grader.
  It installs inert placeholders for `datasets` and `modal` so swebench's pure
  functions can be imported without those optional deps. It serves only the
  opt-in `official_grader.py`, which no committed run has used; the grading
  every recorded result went through is `grade()` in
  `codepilot/bench/swebench.py`, which filters the diff through `grading.py`
  first. Deleting the shim breaks that opt-in path, nothing else.
* `codepilot/bench/suite/fixtures/` is input data for the eval harness, not
  this project's source, which is why it is excluded from ruff. The checked-in
  fixture is **correct code**. The one task that plants a bug in it does so at
  runtime, through the single `mutate` entry in
  `codepilot/bench/suite/tasks.py` — a one-line substitution instead of a
  second copy of the file. The `debug`-tier tasks carry their buggy code inline
  and touch no fixture at all; the other tasks that do use the fixture use it
  unmodified. So there is no bug in that folder to find and
  fix. Do not lint it, and do not "correct" a fixture to match a task's
  expectations.
* The prefix order this repository controls is the system prompt, then this
  file, with the system breakpoint on the last stable block (tools travel as a
  separate request parameter; where the provider places them in the cached
  prefix is the API's business, not this code's) — there is a second, rolling one on the latest message, which
  `CLAUDE.md` explains. Reordering the prefix, or putting anything volatile in
  front of its breakpoint, silently costs money rather than failing.

## Where the reasoning is written down

Read these rather than re-deriving them: `docs/DESIGN.md` for the architecture,
the safety model and the evaluation rules; `docs/MERGE_DECISIONS.md` for why
each piece is shaped the way it is, including the pieces that came from merging
two earlier projects; `bench/STUDY_PLAN.md` for what the study committed to
before it ran. If you are about to argue with a decision, read its entry first.
