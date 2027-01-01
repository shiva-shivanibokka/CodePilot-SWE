# CodePilot-SWE

A coding agent that edits real git repositories, and a benchmark harness for
asking whether that kind of agent — a model choosing its own next step with
tools — beats a fixed, tool-free pipeline on real GitHub issues.

* **The agent** (`codepilot/`) reads code, edits it, runs the tests, and
  checkpoints every turn to a git ref so `codepilot undo` puts it back. It runs
  on any model LiteLLM can reach: Anthropic, OpenAI, Gemini, Groq (free tiers
  included), or a local server.
* **The benchmark** (`codepilot/bench/`) runs that agent and an Agentless
  baseline on SWE-bench Lite under one harness, with one selection rule, one
  grader, and the same prompt base and caching for both.

**What has been measured, and what has not.** The agent's design choices were
measured on CodePilot's own 20-task suite (below). The SWE-bench comparison has
now been run **as a funded pilot**, not as the full design: 10 SWE-bench Lite
instances, one attempt each, on `claude-haiku-4-5-20251001`, for **$2.4892 over
588 calls** including the canary ($2.2959 over 546 for the study itself).
Results and every caveat are in
[`bench/results/haiku-study/RESULTS.md`](bench/results/haiku-study/RESULTS.md).
Every figure above is re-derivable with `python -m bench.analyze_study`; how
that discipline was learned — including an audit that replaced a correct figure
with an incorrect one — is in
[`docs/working-with-ai-tools.md`](docs/working-with-ai-tools.md).

| | agent | agentless |
|---|---|---|
| resolved | **5 / 10** | **1 / 10** |
| model calls | 528 | 18 |
| cost | $2.033 | $0.263 |
| cost per resolution | $0.41 | $0.26 |

All **4 discordant pairs favour the agent and 0 favour the baseline** — there
was no instance the baseline resolved and the agent did not.

**The single largest caveat, stated before the result:** the baseline submitted
**no patch at all on 4 of its 10** instances (malformed JSON, a search string
absent from the file, a prompt over the context bound, and a localisation naming
a file that does not exist). Nothing was graded on those, so its 1/10 is partly
a measure of single-shot plumbing — it resolved **1 of the 6** it actually
submitted. Two of the four are inherent to a pipeline with no feedback loop; two
are implementation gaps a fairer baseline would not have.

**This is not a significant result and must not be written up as one.** Exact
McNemar on those 4 discordant pairs gives two-sided **p = 0.125**, and that is
the *floor* this design can produce: with 4 discordant pairs the smallest
attainable p is 2 × 0.5⁴ = 0.125, so ten instances cannot clear 0.05 even on a
perfect 4–0 split. The defensible claim is directional: a consistent direction
on a sample too small for a significance claim.

The bootstrap interval `bench/STUDY_PLAN.md` asked for is now computed
(`python -m bench.analyze_study`, 10,000 resamples over instances, seed 0):
the paired difference is **+0.400, 95% percentile CI [+0.100, +0.700]**,
identical on every seed tried. That interval excludes zero while the exact test
does not reject, and **the exact test governs** — a percentile bootstrap on 10
lattice-valued pairs is anti-conservative and cannot manufacture the
significance McNemar denies. It is reported because the plan specified it, and
because a wide interval is the honest summary of n = 10.

**The absolute resolve rates are NOT comparable to published SWE-bench Lite
leaderboard numbers.** Grading ran in a local virtualenv, not the official
per-instance Docker image — every row in `main.jsonl` records
`"backend": "local"`.

There is also **no grader-agreement evidence.** `codepilot/bench/official_grader.py`
is wired in but no run of it is recorded here, and `swebench` is not installed
in this environment (`import swebench` → `ModuleNotFoundError`), so it could
not have run. `codepilot/bench/swebench_compat.py` is an *import shim* — it
installs inert placeholders for `datasets` and `modal` so swebench's pure
functions can be imported without its heavy optional deps — and is not itself
a second grader. So nothing here establishes that the local grader and the
official one agree; that comparison is still owed.

Further limits, all measured and listed in the study's RESULTS.md: a harness
ceiling stopped the agent on **5 of 10** instances (the 60-call budget on 4, the
60-step limit on 1), and 3 of its 5 failures were cut off rather than wrong; the
the agent was graded on **9 of 10** (on `django-13401` it submitted a patch
whose source changes were all dropped, so there was nothing to apply) and the
baseline on **6 of 10**, having submitted nothing on 4; two instances
(`django-12308`, `django-13551`) are easier than intended because their `empty`
arm partly passes; the surviving 10 instances span only **django and sympy**;
and **10 of the 20** sampled candidates were excluded (`instances.sample(20,
seed=0)`), each by the free gold/empty check with a measured cause, not a
prediction.

The **full** design in [`bench/STUDY_PLAN.md`](bench/STUDY_PLAN.md) — 50
instances, 3 seeds, N = 3 budget matching, official Docker images — remains
**not run**.

---

## Where this came from

Two projects by the same author, merged with their history intact
(`git log` shows both; `git log --follow` traces moved files):

* **CodePilot-Agent** — the base: the agent loop, a fixed-pipeline comparison
  arm, tools, workspace, permissions, CLI, web UI, hosted mode, and a 20-task
  eval suite with committed results.
* **Autonomous-SWE-Agent** — the SWE-bench Lite harness, the Agentless
  baseline, a multi-provider LiteLLM client, a no-Docker workspace backend, a
  BM25 search tool, and a GitHub issue→PR integration.

What was kept, rewritten, ported and dropped — and the evidence for each — is
in [`docs/MERGE_DECISIONS.md`](docs/MERGE_DECISIONS.md). The design rationale
is in [`docs/DESIGN.md`](docs/DESIGN.md). In short: one agent (CodePilot's
loop) on a LiteLLM client; Autonomous-SWE-Agent's loop, tools, API and
frontend removed after their unique behaviour was ported; its harness and
Agentless pipeline rebuilt on CodePilot's substrate after several grading
defects were reproduced and fixed.

---

## Install

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # one key, for the provider of the model you use
codepilot doctor            # wiring checks; no key needed
```

## Use the agent

```bash
codepilot run "add retry logic to fetch.py"                    # default model: claude-opus-5
codepilot run --model gemini/gemini-2.5-flash "..."            # any LiteLLM model string
codepilot chat                                                 # a conversation; Ctrl-C steers
codepilot undo                                                 # revert the last turn
python -m codepilot.webui                                      # a local browser UI
python -m codepilot.integrations.github.solve <issue-url>      # issue in, diff out (--open-pr to push)
codepilot serve --check                                        # hosted mode; see DEPLOYING.md
```

A `CODEPILOT.md` at your repository root is added to the system prompt.

### Or use the tools from another client, over MCP

```bash
python -m codepilot.mcp --root /path/to/repo
```

Run that from this checkout: the package is not installed, so `-m` only
resolves when the repository root is on `sys.path`. A client launches the
server from its own working directory, so the config needs `cwd` and the
interpreter that has the dependencies:

```json
{"mcpServers": {"codepilot": {
  "command": "/path/to/CodePilot-SWE/.venv/bin/python",
  "args": ["-m", "codepilot.mcp", "--root", "/path/to/repo"],
  "cwd": "/path/to/CodePilot-SWE"
}}}
```

(On Windows the interpreter is `.venv\Scripts\python.exe`.)

Tools arrive prefixed -- `codepilot_read_file`, `codepilot_edit_file` -- because the
registry's bare names would collide with the client's own and with every other
connected server's.

[`codepilot/mcp.py`](codepilot/mcp.py) is hand-rolled against the 2025-11-25
specification, with no SDK: MCP over stdio is newline-delimited JSON-RPC, and a
tool server answers three methods plus `ping`. Writing them out keeps the
mapping from the `@tool` registry to the protocol readable, which is the part
worth reading.

**Nine of the eleven tools are served; `run_command` and `run_tests` are not.**
Not because the permission gate fails -- it does refuse what it cannot ask a
human about, and on a pipe there is nobody to ask -- but because
`DEFAULT_ALLOWED` contains `python`, `node`, `make` and `cargo`, which are
*allowed*, not asked about. A client calling `python -c "..."` would get
arbitrary code execution as you, outside the root. So the command tools are
withheld unless you pass `--allow-shell`, which says so in `--help`.

What the remaining nine do guarantee: paths stay inside `--root` by the
containment check, and a write to a file not read in full is refused by the
freshness gate. Both are tested here over the wire. An earlier version of this
section claimed the server "is not a shell"; it was wrong, and
[D51](docs/MERGE_DECISIONS.md) records why.

---

## Architecture

```
codepilot/
├── llm.py            the provider seam: LiteLLM, cache breakpoints, usage, cost, errors
├── providers.py      provider registry (which key a model needs, which have free tiers)
├── context.py        the conversation: history, compaction, cache breakpoint placement
├── workspace.py      real files: containment, read-before-write, line endings, checkpoint/undo
├── permissions.py    command allowlist and denylist, budgets, test-file protection
├── tools.py          11 tools, and the one place a tool call is executed
├── search_index.py   BM25 over 30-line chunks (the search_code tool)
├── indexer.py        AST symbol index (the find_symbol tool)
├── sandbox/          where commands run: local (tree-killing timeouts) and docker
├── agent/
│   ├── loop.py         the agent: the model chooses each step
│   └── pipeline.py     a fixed plan/code/test/debug/review graph (comparison arm)
├── bench/
│   ├── checkout.py     base-commit-only clone, baseline, diff, pristine restore
│   ├── environment.py  one task environment: local venv backend or Docker backend
│   ├── grading.py      what of an agent's diff may reach grading
│   ├── swebench.py     dataset, graded test command, exact-id grading
│   ├── testlog.py      per-test outcomes from pytest and Django logs
│   ├── prompts.py      the shared prompt base and each arm's half
│   ├── agentless/      localise, sample N patches
│   ├── selection.py    choosing among N candidates (both arms)
│   ├── harness.py      every arm on one instance, in one environment
│   ├── run.py          the CLI; estimate.py prices a study
│   └── suite/          CodePilot's own 20-task suite and its runner
├── integrations/     GitHub issue -> PR; Prometheus/OpenTelemetry from the event stream
├── cli.py, webui.py, server.py, http_api.py, session.py, replay.py, doctor.py
```

**One substrate.** Every arm — the loop, the fixed pipeline, Agentless — uses
the same client, the same event stream and the same safety layer. On SWE-bench
both arms also share the environment (cloned and set up once per instance,
restored before every attempt), the system-prompt base with its single cache
breakpoint, the temperature schedule, the selection rule and the grader. What
differs is tabulated in [`codepilot/bench/prompts.py`](codepilot/bench/prompts.py).

**Grading that cannot be gamed by the obvious routes.** Each was a reproduced
defect in one of the source projects (decisions D9, D16):

* the checkout holds the base commit only — no remote, no later history, so
  the gold fix is unreachable (`tests/test_bench_checkout.py`);
* grading restores a pristine tree and applies only the agent's source diff;
  test files, `conftest.py` and pytest configuration are dropped
  (`test_an_agent_written_conftest_cannot_flip_the_result` shows the conftest
  attack working when live, then failing when graded);
* every FAIL_TO_PASS and PASS_TO_PASS id is looked up exactly in the parsed
  log — no `-k` substring matching, no 20-test cap, no `-x`.

**Selection.** With N candidates (N agent attempts, or N Agentless samples),
every candidate is applied to a pristine tree, the tests nearest the changed
files are run in full, regressions are found test by test, and the largest
group of equivalent regression-free patches wins. Autonomous-SWE-Agent took
the first candidate that broke nothing, judged by pass/fail counts under `-x`.
Agentless's reproduction-test generation is **not** implemented.

---

## The benchmark

```bash
# Check the harness on an instance: no model, no key. gold must resolve, empty must not.
python -m codepilot.bench.run --instances pallets__flask-4992 --arms gold empty \
    --setups bench/setups.json

# Both arms, one attempt each
python -m codepilot.bench.run --instances pallets__flask-4992 --arms agent agentless \
    --model gemini/gemini-2.5-flash --setups bench/setups.json --max-total-usd 2

# Budget-matched: 3 agent attempts vs 3 agentless samples, 50 sampled instances, Docker
python -m codepilot.bench.run --sample 50 --seed 0 --attempts 3 --arms agent agentless \
    --backend docker --image official --model ... --max-total-usd 20 --dry-run

# CodePilot's own task suite
python -m codepilot.bench.suite.runner --dry-run
```

Results are written one JSON line per (instance, arm) as they finish, with
anything key-shaped redacted. A run the provider refused to serve is marked
`infra_error` and excluded, never scored as a failure.

**Spend controls** (MERGE_DECISIONS D25–D41). A paid model needs
`--max-total-usd`, at most the project maximum of $20
(`bench.run.PROJECT_MAX_USD`), and a published price — an unpriced model is
refused. Every request is reserved at its worst-case cost in a user-level
SQLite ledger (`~/.sop_eval/codepilot_swe/`) before it is sent,
atomically against the cap, and settled to its real cost after; a request
that dies mid-flight stays charged at its worst case. One retry at most;
any other 4xx, or a reply from a different model than requested, aborts the
run. Compaction calls count. A cap that is not a positive, finite number of
dollars is refused at the gate and again in the ledger — `nan` compares False
against every bound, and once disabled the cap entirely. The cap bounds
*recorded* worst case, not the provider's bill: see STUDY_PLAN.md's caveats. One paid run at a time (a lock file with stale
recovery). `--dry-run` prints the design's worst case from its caps and
refuses if it exceeds the cap; `--response-cache` replays identical requests
for free.

**Backends.** `local` runs in a per-task virtualenv with bash and with
provider keys removed from the environment — **no isolation**: the model's
commands run as you, so use it only on repositories you would run yourself.
`docker` mounts the checkout into a container that loses its network before
the model's first command; `--image official` uses the instance's published
SWE-bench image. The Docker path is tested here against the one official
image present on the development machine (`pallets__flask-4992`), with the
local fixture task, and the harness check below ran `pallets__flask-4992`
through it end to end (gold resolved, empty did not). No model has been run
through it.

---

## What has been measured

### CodePilot's own suite (carried over, unchanged)

Measured by CodePilot-Agent on 1–2 September 2026, with Anthropic models,
before the merge. Raw files: [`bench/results/codepilot-suite/`](bench/results/codepilot-suite/).
Read them with these limits: **20 author-written tasks** (15 small, 5 on one
2,007-line fixture), **one run per configuration** (two for the loop arm on
the small tasks and for the large retrieval comparison), and a **ceiling
effect** — almost every configuration passed almost every task, so the pass
rates cannot separate the configurations; only cost can.

| experiment | finding | evidence |
|---|---|---|
| 1. loop vs fixed pipeline, 15 tasks, `claude-opus-5` effort low | both 15/15; cost per completed task $0.1838 (pipeline) vs $0.0422 (loop), 4.4x; the loop's repeat run cost $0.6396 against $0.6331, 1.0% apart | `2026-09-01-2210-arms.json`, `2026-09-01-2216-loop-repeat.json` |
| 2. `edit_file` vs `write_file` | 15 small tasks: `write_file` $0.0444 vs `edit_file` $0.0868 per completed task (15/15 both); 5 large tasks: `edit_file` $0.3691 vs `write_file` $0.6134, 1.66x (5/5 both); 0 of these 40 runs deleted a function that had to survive | `2026-09-01-2231-edit-style.json`, `2026-09-02-0456-large-edit-style.json` |
| 3. AST index vs regex search | no difference beyond noise: on the large fixture `find_symbol` was 6.8% cheaper than `search` in one run and 10.8% dearer in the repeat (5/5 everywhere; small tasks 14/14 vs 15/15, one run excluded as a provider outage) | `2026-09-01-2306-retrieval.json`, `2026-09-02-0502-…`, `2026-09-02-0509-…` |
| 4. routing vs effort, 5 large tasks | `claude-sonnet-5` $0.0869 vs `claude-opus-5` $0.5257 per completed task at effort low (6.0x), 5/5 each; Opus effort low→high moved cost 9.7% | `2026-09-02-1436-large-effort.json` |

The figures are recomputed from the files' `summary` blocks (cost per
completed task); CodePilot-Agent's original README quoted some as per-task
medians, which differ slightly (for example 4.19x for experiment 1). Across
all 150 recorded runs, none lost a function the task required to survive.

Two caveats added in the merge. The old runner graded in the agent's own tree,
so an agent-written `conftest.py` could have changed a result; none of the 150
recorded runs lists one among its edited files, but files created through
`run_command` are not recorded there (D16). And the tool set has since gained
`search_code`, so a configuration using "all tools" today is not the one
measured.

### Autonomous-SWE-Agent's recordings (carried over, unchanged)

Eight runs — its agentic loop and its agentless pipeline on four hand-picked
SWE-bench Lite instances, `claude-sonnet-5`, local backend, August 2026 — in
[`bench/results/autonomous-swe-agent-recordings/`](bench/results/autonomous-swe-agent-recordings/).
They were graded by the harness this merge replaced (20-test cap, `-k`
substring selection, `-x`, history-leaking clone), so their `resolved` flags
are not comparable to anything this harness produces. They are kept because
they were the first measured SWE-bench token counts available. The study's
cost estimate is now built on this repository's own smoke run (below); these
recordings are kept beside it for comparison (STUDY_PLAN.md, "Cost estimate").

### Harness validation (not a result)

The gold/empty check on the four smoke instances, no model calls
([`bench/results/harness_check/`](bench/results/harness_check/), 2026-10-02):
on `pallets__flask-4992` (Python 3.11 venv, and the official SWE-bench image)
and `sympy__sympy-18199`, `-22714`, `-24213` (Python 3.12 venv), the gold patch
resolves with every required test passing, and an empty patch leaves the
FAIL_TO_PASS test failing with every PASS_TO_PASS test passing. Running it
exposed a gap in the check itself, fixed before these rows were produced
(MERGE_DECISIONS D20).

### Smoke test of the pipeline (not a result)

Both arms on the same four instances with a local 7B model,
`ollama/qwen2.5:7b` at a 16k context, N = 1, seed 0
([`bench/results/smoke/`](bench/results/smoke/), 2026-10-02). Every stage
ran end to end on real instances, including Docker for flask-4992; **0 of 8
resolved**, as expected of a 7B model. Each row records tokens, calls, wall
time and a transcript. The run exposed two harness problems that were fixed
before the committed rows (MERGE_DECISIONS D23, D24).

### SWE-bench comparison

**The funded pilot ran** on 2026-10-05: 10 Lite instances, one attempt each,
`claude-haiku-4-5-20251001`, `--max-calls 60 --max-cost 0.75` per attempt,
local grading backend. Agent **5/10** vs agentless **1/10**, 4–0 on discordant
pairs, $2.4892 over 588 calls including the canary. Exact McNemar two-sided **p = 0.125** (not
significant, and the floor for this design); bootstrap 95% CI for the paired
difference **[+0.100, +0.700]** around a point estimate of +0.400
(`python -m bench.analyze_study`). Full write-up, the 10 exclusions with their
measured causes, and the deviations from this plan:
[`bench/results/haiku-study/RESULTS.md`](bench/results/haiku-study/RESULTS.md).

Scope limits that keep this a pilot rather than a score: grading in a local
virtualenv (so **not leaderboard-comparable**), no grader-agreement evidence,
a ceiling stopping the agent on 5 of 10, the baseline submitting nothing on 4 of
10, two instances easier than intended, and a
corpus spanning only django and sympy.

**The full design in [`bench/STUDY_PLAN.md`](bench/STUDY_PLAN.md) is still not
run** and not funded: 50 instances, 3 seeds, both arms budget-matched at N = 3,
official per-instance Docker images, an issue/gold-patch mismatch analysis, and
a priced estimate of **$4.69–$161.88** depending on the model (26.9M input and
1.1M output tokens, scaled from the smoke run's measured counts; roughly three
times that if instances are harder and a stronger model works longer than the
7B smoke model did).

---

## Limitations

* **The SWE-bench result is a 10-instance funded pilot, not a score**, as above.
  It is not leaderboard-comparable (local grading), a ceiling stopped the agent
  on 5 of 10, the agent was graded on only 9 of 10 and the baseline on 6 of 10.
  The harness is also
  exercised end to end offline with a scripted model
  (`tests/test_bench_e2e.py`) and on four real instances with a local 7B model
  (the smoke test).
* **The in-repo grader is not the official one.** It applies the official
  criterion (every FAIL_TO_PASS and PASS_TO_PASS id passes), in this
  repository's environment. Django support is implemented from SWE-bench's own
  log format; it has now graded 7 real Django instances end to end in the
  pilot, but only against this local grader — it has never been checked against
  the official one, so grader agreement is still unestablished.
* **Selection without reproduction tests.** Agentless's strongest selection
  signal is missing, which likely understates that arm when N > 1.
* **Budget-matched means matched attempts, not matched dollars.** An agent
  attempt costs several times an Agentless sample; the cost columns show it.
* **The local backend is not a sandbox.** It narrows the blast radius
  (denylist, scrubbed keys, a temp checkout, tree-killing timeouts); it does
  not contain a model that is trying to escape.
* **Free tiers are rate-limited**, and whether a key is on a free tier is a
  property of the account that this code cannot check. Reported costs are list
  prices, not what a free tier bills.
* **Hosted mode is single-tenant**, and still reads the caller's key from an
  `X-Anthropic-Key` header, whatever the provider ([DEPLOYING.md](DEPLOYING.md)).
* **Python repositories only** in both benchmarks.

---

## Related work

* **SWE-agent** (Yang et al., 2024) argued that the *agent–computer interface*
  — purpose-built commands for viewing, searching and editing, with concise
  feedback — matters as much as the model. CodePilot's tools follow that line:
  ranged reads, exact-string edits that refuse ambiguous matches, errors
  returned as results.
* **Agentless** (Xia et al., 2024) showed that a fixed pipeline — hierarchical
  localisation, sampled repairs, regression filtering, reproduction tests and
  majority voting — competes with agents at a fraction of the cost. It is the
  baseline here, minus reproduction tests.
* **Aider's edit formats** (Gauthier, ongoing benchmarks) found that how a
  model is asked to express an edit — whole file, search/replace blocks, unified
  diff — changes both success and cost. CodePilot's experiment 2 is a small
  instance of the same question; Agentless here uses search/replace.
* **OpenHands** (Wang et al., 2024; formerly OpenDevin) is an open platform for
  software agents acting through a sandboxed shell, editor and browser, with
  CodeAct-style action spaces. It is the closest full-scale relative of the
  agent arm.
* **Reflexion** (Shinn et al., 2023) has agents reflect on failed attempts in
  language and retry. The budget-matched mode here deliberately does **not** do
  this: N attempts are independent, so the comparison with N independent
  samples stays like for like. Feeding one attempt's failure into the next is
  an obvious follow-up.

---

## Development

```bash
pytest -q          # 607 passed, 1 skipped (the opt-in Docker test); no key, no network
ruff check .
python -m codepilot.doctor
```

The tests use scripted models. The skipped test runs the Docker backend
against an image you name:
`CODEPILOT_DOCKER_IMAGE=swebench/sweb.eval.x86_64.pallets_1776_flask-4992:latest pytest -k docker`.
CI (`.github/workflows/ci.yml`) runs lint, tests and `doctor` on Ubuntu and
Windows with Python 3.11 and 3.12, checks the suite's fixtures, and builds both
Docker images.

Licence: MIT ([LICENSE](LICENSE)).
