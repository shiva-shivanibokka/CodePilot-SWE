# "I cannot reproduce this" is not "this is wrong"

Notes for the next engineer working on this benchmark with an AI coding tool —
and for anyone who reviews work, or asks a model to.

---

## The toolchain, and what each part is actually for

The Python harness and the Next.js replay console are both worked on in
**VS Code**, with **Claude Code** driving multi-file changes from the terminal.
`CLAUDE.md` at the project root is the instruction file; `.claude/skills/` holds
the two procedures worth repeating, and `.claude/hooks/` holds the one rule that
is not allowed to depend on anyone reading anything.

The split between those last two is the part worth explaining, because this
repository got it wrong for a while.

A **skill** is a procedure a model loads when it recognises the situation.
`spend-money/SKILL.md` is four pages on which cap binds at which layer, why
`Budget` is post-hoc, and how to reconcile the provider's bill against the
shared ledger. All of it is necessary and none of it is enforcement: a skill is
read, and a model that does not recognise the situation does not read it.

A **hook** runs whether or not anyone recognises anything.
`.claude/hooks/paid-runs-are-deliberate.py` blocks a Bash command that would
start a paid benchmark run, unless the command carries `--dry-run`, selects only
the `gold`/`empty` arms, or is prefixed `SPEND_APPROVED=1`.

Why that needed to be a hook rather than another paragraph:

```
python -m codepilot.bench.run --sample 20 --seed 0 --arms agent agentless ... --dry-run
python -m codepilot.bench.run --sample 20 --seed 0 --arms agent agentless ...
```

The second one spends up to twenty dollars. `--arms` **defaults** to the paid
arms (`codepilot/bench/run.py:194`), so even dropping that flag bills. There is
no typo that turns a paid run into a free one — every typo runs the other way,
and the expensive command is the shorter one.

The gate **refuses** rather than warns. Refusing a run that was fine costs one
retry — adding `--dry-run`, ten characters — and the person sees it happen.
Letting a
paid run through costs money and is silent until the bill arrives. Those are not
comparable, so it fails closed: if it finds the billing module and cannot work
out whether the run is free, it blocks.

Two things about it that are worth more than the hook itself:

- **Its first version blocked `grep -rn codepilot.bench.run docs/`.** It matched
  the module path anywhere in the command, so reading *about* the command
  counted as running it. That is the same mistake this document spends 150 lines
  on — treating a string that mentions a thing as the thing — made by the guard
  written to prevent an expensive one. It is now matched only as an invocation.
- **It was shown red before it was believed.** `tests/test_paid_run_hook.py`
  **reads the runbook's commands out of `bench/STUDY_PLAN.md`** and drives each
  one through it: the harness check and both dry runs must pass, the canary and
  the main run must block. An earlier version of that test hard-coded four
  commands and called them copies of the runbook. They were paraphrases, several
  flags short, and the runbook holds eight `codepilot.bench.run` commands rather
  than four — so the sentence "if this file stops matching the document, trust
  the document" could not be acted on by anything. It is now read from the
  document. Then the gate was disabled, `--dry-run` recognition removed, and the
  old match restored, and the tests were checked to fail each time. A guard only
  ever run against correct input is a line in a test file.

One known false positive, left in deliberately: `echo python -m
codepilot.bench.run` is blocked. Telling a command from the same words passed as
an argument needs a shell parser, and narrowing the match that far would let
through the shapes that matter.

**Copilot** is not used here. It is named only because the question comes up;
padding a tool list is its own kind of unreproducible claim.

Every figure in this repository's **study write-up** is re-derivable from
committed data with one command. That discipline exists because the repository
was caught publishing figures that were not — and it is still not uniform:
`docs/DESIGN.md` carries measured numbers with nothing to re-derive them from. But the more useful story is what happened
*next*: the audit that caught them replaced a correct figure with an incorrect
one, in three documents and two tests, for a reason that was specific,
plausible, and wrong.

The lesson, and it is the one that transfers furthest: **"I cannot reproduce
this" and "this is wrong" are different findings.** Collapsing them is how a
careful review makes things worse.

---

## Re-derive everything, first

Before reading further, run this. It reads only committed data, calls no model,
and spends nothing:

```bash
python -m bench.analyze_study
```

It prints the resolve rates, the contingency table, the paired difference, the
exact McNemar p-value, the bootstrap interval, the per-arm spend and call
counts, the stop reasons and the submission counts. Every figure in `README.md`,
`bench/STUDY_PLAN.md` and the replay page should match it to the cent.

If one does not, the figure is the suspect — **and so is this script.** That is
the whole point of what follows.

---

## What happened here

An external audit on 2026-10-13 checked the study write-up against the
committed JSONL rather than against the prose. It made four findings — three
figures it could not re-derive, and one caveat that had not been disclosed.
Three of the four were straightforwardly right:

- **The step ceiling did not bind as often as claimed.** The agent arm's
  `stopped_by` values are 4 `budget`, 1 `step limit`, 5 `finished`. The
  write-up had attributed every harness stop to the step ceiling. The two were
  conflated for an honest reason worth knowing: `MAX_STEPS = 60`
  (`codepilot/agent/loop.py:28`) counts *agent steps* and `--max-calls 60`
  counts *model calls*, and both were 60 — indistinguishable by eye, separable
  only by label.
- **The failure split was inverted.** Of 5 unresolved attempts, 3 were cut off
  by a ceiling and 2 stopped by the agent's own choice. The write-up said the
  opposite. Note *why* the wrong version survived: it supported the tidier
  sentence, "half capacity, half reasoning". A number that tells a better story
  gets less scrutiny, and that is a property of the reader, not the number.
- **An undisclosed caveat.** The baseline produced no patch at all on 4 of 10
  instances. A comparison against a baseline that submitted nothing 40% of the
  time means something different from one that submitted and failed.

The remaining one — the spend figure, which the audit listed first — is the
interesting one.

---

## The audit's correction was itself a defect

The audit found that `$2.4892 over 588 calls` — published in three documents —
could not be reproduced by summing `cost_usd` and `model_calls` over the result
rows, which gave `$2.7432 over 604`. It reasoned, specifically and plausibly,
that the figure had been read off the study machine's local SQLite spend
ledger, which is not in the repository. It concluded the published figure was
unsourced and replaced it with the row sums.

The row sums were wrong.

`LLMClient.spent(tag_prefix)` matched spend tags **by prefix**. The arm tags
were `<instance>:agent` and `<instance>:agentless` — and `<instance>:agent` is
a prefix of `<instance>:agentless`. The arm order is randomised, so roughly
half the time the agentless arm ran first and its calls, cost and tokens were
absorbed into the agent row.

The signature had been sitting in the committed data the entire time, and you
can still find it yourself:

```bash
python -c "
import json
rows = [json.loads(l) for l in open('bench/results/haiku-study/main.jsonl') if l.strip()]
print([(r['instance_id'], r['model_calls']) for r in rows if r.get('model_calls', 0) > 60])
"
```

Four agent rows report **62 model calls under a 60-call ceiling**. A count
above its own cap is arithmetically impossible. Each such row is an instance
where the agentless arm ran first.

| | calls | USD |
|---|---|---|
| row sums, as published after the audit | 604 | $2.7432 |
| agentless spend double-counted | −16 | −$0.2540 |
| **corrected** | **588** | **$2.4892** |

Which is the figure the audit removed. The study machine's ledger holds exactly
588 settled rows totalling $2.4892 — two independent derivations agreeing to the
cent. That ledger is **not** in the repository, so this is the one figure here
you cannot check for yourself; it is recorded in `docs/MERGE_DECISIONS.md`. The
row-sum arithmetic above you can.

So the sequence was: a correct-but-unreproducible number, replaced by a
reproducible-but-wrong one, by a review whose reasoning about the discrepancy
was entirely sensible and entirely mistaken.

The raw rows were deliberately **not** rewritten. The impossible rows are still
there, and `analyze_study` accounts for the double-count. Evidence of a bug is
worth more in the repository than a tidy file.

---

## The rule, and how to apply it to your own work

When a published figure resists derivation, you have **three** hypotheses, not
one:

1. The figure is wrong.
2. Your derivation is wrong.
3. The instrument that produced the figure is wrong — in a way that makes the
   figure right and the derivation wrong, or vice versa.

The audit considered only the first. It is the obvious one, and in this case it
was the wrong one.

Practical sequence, in cost order:

- **Look for an impossibility before you look for a cause.** A count above its
  ceiling, a rate above 1.0, a total below one of its parts, a duration longer
  than the run. These are free to check and they point straight at the
  instrument. The audit itself noted that $2.4892 was *lower than the main run
  alone* and therefore could not be a superset total — and treated that as
  evidence against the figure rather than evidence about the measuring.
- **Ask what a wrong instrument would look like.** Prefix matching, off-by-one
  windows, double counting across a randomised order — these produce data that
  is internally inconsistent in a specific, findable way.
- **Report "unreproducible" as unreproducible.** It is a complete, useful
  finding on its own. Write down what you could not derive, what you tried, and
  what you would need. Do not upgrade it to "incorrect" to make it actionable,
  and above all do not *edit* on the strength of it — this audit changed three
  documents and two tests.
- **Weigh how much the number is load-bearing before you change it.** Spend
  figures here moved cost-per-resolution and a headline multiple (7.7× rather
  than 8.6×). The resolve rates, contingency table, McNemar and bootstrap were
  untouched: the bug moved money and calls, never outcomes. Knowing which of
  your numbers a given bug *cannot* have touched is most of triage.

This matters especially when the reviewer is a language model. A model asked to
review will find something — the instruction all but guarantees it — and a
confident, specific, plausible explanation for a discrepancy is exactly what it
produces best. That is the output this repository already learned not to act on
directly.

---

## What this does not cover

- **`analyze_study` is itself an instrument.** It reads the same rows and can
  carry the same assumptions. The ledger cross-check that settled the spend
  figure is not in the repository, so that particular reconciliation cannot be
  repeated here.
- **The sample is 10 paired instances.** McNemar's p = 0.125 is the *smallest
  attainable value* with 4 discordant pairs — the study cannot produce
  significance at this size, whatever the effect. `README.md` says so; do not
  quote the difference without it.
- **Four of the committed test modules cannot be imported without `litellm`
  and `PyGithub`**, which are not installed by default. `pytest` from a bare
  checkout reports collection errors that are missing packages, not failures.
- **`docs/DESIGN.md` still carries figures with no re-derivation command
  beside them.** The discipline is not yet uniform across every document.

---

## The same discipline, in two other repositories

- **[Autonomous-ML-Pipeline-Builder](https://github.com/shiva-shivanibokka/Autonomous-ML-Pipeline-Builder)**
  — a prompt told the model not to leak test data into training. Nothing
  enforced it, and the leak shipped in a downloadable artifact. Fixed with an
  AST check: *enforce the rule in code.*
- **[Autonomous-Research-Report-Agent](https://github.com/shiva-shivanibokka/Autonomous-Research-Report-Agent)**
  — three of four quality scores were the model's estimate of quantities its
  own prompt defined as arithmetic, and one shipped demonstrably wrong. Fixed by
  counting those three and labelling the fourth, which is a real judgement:
  *compute what is countable.*

Enforce the rule, count what is countable, re-derive what you publish — and
when the derivation disagrees, suspect the ruler as well as the thing measured.

### What a review found in the gate itself

The gate above was written, documented, probed against sixteen commands, and
then reviewed. The review found that it refused **runbook step 7** — the
`--break-stale-lock` recovery command you reach for *after* a paid run has
died — and every free `codepilot.cli` subcommand, `sessions` and `doctor`
included, each with the reason "`--arms` defaults to agent and agentless",
naming a flag those commands do not have. One rule had been written for one
entry point and applied to all of them.

It also found what the gate could not see:

- **`codepilot.bench.suite.runner`**, whose `--arms` defaults to `["loop"]` and
  whose `--max-total-usd` defaults to **5.00**. It bills with no flags at all —
  a worse default than the module the gate was built around — and the gate did
  not know it existed.
- **`.venv/Scripts/python.exe -m codepilot.bench.run`**, which is how this
  project's own interpreter is invoked on Windows. The leading path and the
  `.exe` each broke the pattern independently.
- `python -X utf8 -m …`, `python -mmodule`, `bash -c "…"`, `'python' -m …`,
  and the console script `codepilot` that `pyproject.toml` declares, which
  reaches the same code with no `-m` for a gate keyed on `-m` to match.

The rewrite tokenises instead of pattern-matching and carries one rule per
entry point. Tokenising alone was still not enough: `shlex.split` does not
break on shell operators, so `cd /repo;python -m codepilot.bench.run` kept
`/repo;python` as a single token and sailed through, along with `&&python`,
`|python` and `(python`.

Two things worth keeping from this:

**The gate was tested only against the commands it was designed for.** Sixteen
probes, all of them shapes already in mind. Nothing was tried that the author
had not already thought of, which is the one thing a probe set cannot tell you
about itself.

**The review was also wrong about the most alarming thing it said.** Its
leading finding was that `args` is not a field in the hook schema, so the hook
never fired at all — evidenced by two third-party plugin files that happen not
to use the field. The documentation lists `args` as the exec form and
*recommends* it for hooks that reference `${CLAUDE_PROJECT_DIR}`. Had that been
taken at face value, the fix would have been to rewrite a working
configuration. **"I could not find it" is not "it does not exist"** — which is
the same distinction this document opens with, arriving from the other
direction: there the audit upgraded *unreproducible* to *wrong*, here a
reviewer upgraded *unattested* to *unsupported*. Both are the step from "my
instrument did not show it" to "it is not there."

### What a second review found in the rewritten gate

The rewrite above was tokenised, documented, driven against thirty-odd
commands and called done. A later whole-repo review — run because per-component
reviews cannot see drift between components — walked past it three times.

All three were the same mistake wearing different clothes. **The gate read the
command differently from the thing that would actually run it, and every single
disagreement fell on the allowing side.**

- `--arms` is `nargs="+"`, so argparse keeps the **last** spelling. The gate
  read the first occurrence and stopped. `--arms gold --arms agent agentless`
  was a free verdict on a paid run.
- `-C`/`--directory` takes a value (`codepilot/cli.py:327`), so the first token
  that is not a flag is that **value**. `codepilot -C sessions run "fix it"`
  read as `sessions` — free — while argparse read `run`, which starts an agent
  turn. This one was already written down, in the gate's own docstring, as a
  blind spot that was "contrived". It was not contrived; it was reachable by
  the repository's own most ordinary flag.
- A `python -c` body is **Python source**, not a shell command. Re-tokenising
  it as one made the bare module name in `import codepilot; …` look like the
  `codepilot` console script invoked with no subcommand, which is free — and a
  free verdict meant the rest of the body was never examined.

The same review found the gate **refusing two of its own runbook's mandatory
steps**: the image list at `bench/STUDY_PLAN.md:200` and the ledger read at
`:234`. Both are `python -c`, both read a local file, neither can bill, and the
second is what you run *immediately after a paid run ends* to find out what it
cost. A gate that blocks its own runbook does not get obeyed; it gets routed
around, and then it is guarding nothing.

Three things worth keeping:

**A blind spot you have written down is not a blind spot you have measured.**
The flags-versus-values gap was documented, reasoned about, and dismissed as
contrived in the same paragraph that named it. Writing it down felt like
handling it. The `-C` case was two tokens away the whole time.

**Fixing a bypass can hide the next one.** Closing the `python -c` hole took
two changes, and each independently blocked the obvious test case. Only a body
with a bare `codepilot` *after a semicolon* separates them — without that case
one of the two fixes would have shipped with nothing able to tell whether it
worked. Every change here now has a mutation that makes a test fail; the one
change that had none was re-scoped and tested as what it actually is, a
false-positive fix.

**Over-blocking is still the cheap direction, but it is not free.** The
refusals this gate collected — runbook step 7 in the first round, two read-only
runbook steps in the second — all landed on recovery and measurement, the
moments when someone is already having a bad time. Failing closed is right. It
does not excuse failing closed on the wrong things.

### What the third review found: the fix was the next bypass

The section above ends by saying over-blocking is the cheap direction. The
change it describes acted on that, and removed a real false positive — the gate
was refusing two read-only steps its own runbook makes mandatory. The allowance
it added was written per **module**, and its commit message called the two
modules it named "the two read-only modules".

One of them is the module that bills. `codepilot/llm.py` holds `Ledger`, which
reads a local JSONL file and is what the runbook's step 5 needs, and
`LLMClient`, whose `chat()` calls `litellm.acompletion`. `LLMClient()` leaves
`max_total_usd` at `None`, so it has no spend cap at all. The allowance made
this free:

```bash
python -c "import asyncio; from codepilot.llm import LLMClient; asyncio.run(LLMClient().chat([{'role':'user','content':'go'}]))"
```

The same command is refused by the version of the gate *before* that commit.
Fixing a false positive had opened an uncapped bypass — which is not a trade
this gate gets to make, because the two sides are not comparable and the whole
gate is built on saying so.

The unit was wrong, not the idea. The two runbook steps do not need a module;
they need a **name** — `Ledger` from one module and `sample` from the other.
The allowance is per symbol now, and the body is read with `ast.parse` instead
of matched with a regex, because a `python -c` body is a Python program and the
parser is the honest reader of one. That also makes `exec`, `__import__`,
`importlib` and `getattr` visible as what they are: ways of reaching a module
without naming it, each of which now refuses the body.

Two more came out of the same review, both small, both the shape the section
above names:

- `--arms=agent` is a spelling argparse accepts and a test for a token equal to
  `--arms` does not see. It missed `--arms gold --arms=agent`, and it refused
  the free `--arms=gold` while printing a reason about a default that command
  had overridden. Wrong in both directions from one omission.
- In the CLI rule, one recognised free name anywhere on the line satisfied the
  rule before the unknown-subcommand branch was reached, so
  `codepilot sessions run-all` was allowed. Nothing bills today, because
  argparse rejects that name — it bills the day someone adds a paid
  subcommand.

And one that was not in the gate at all but in the test of it: the mirror test
that keeps `CLI_SUBCOMMANDS` in step with `cli.py` read the subparsers with
`sub\.add_parser\(\s*"([a-z_]+)"`. Because the pattern ends in a closing quote,
a name holding anything outside `[a-z_]` did not match at all. It was not
reported missing; it was absent from the set being compared, and the test
passed. Adding `sub.add_parser("run-all", …)` to `cli.py` left it green.

Two more things worth keeping, on top of the three above:

**A false positive and a bypass are not two sides of one dial.** It is tempting
to read a gate's mistakes as a single tuning problem and to treat removing a
refusal as progress. They are different failures with different costs, and this
gate's own docstring says so in the first paragraph. The allowance was added in
good faith, in the direction the previous review asked for, and it still had to
be wrong about `codepilot.llm` only once.

**Widen the unit until it is the thing you actually checked.** "These two
modules are read-only" was never checked; "`Ledger` and `sample` are read-only"
was. A permission written at a coarser grain than the evidence for it is a
guess with a citation attached. The same error sat in the test's regex: the
character class was written for the names that happened to exist, not for the
names argparse accepts.

The gate is not complete and this document should not be read as saying it is.
Three gaps are open, listed in `CLAUDE.md` and in the hook's own docstring: the
flags-versus-values gap for every target but `codepilot.cli`; `-h` reaching the
rules as a flag value, which skips them entirely because the help check runs
first; and Python source arriving by any channel other than `-c` — a heredoc, a
pipe, a file written first and run after — which the gate does not see at all.
The last one predates all of this work and is not narrowed by it. A hook handed
one command string cannot read a process's stdin or a file that does not exist
yet, and no amount of parsing that string will change that.
