# Agent vs agentless on SWE-bench Lite — Haiku 4.5, 2026-10-05

**Headline.** On 10 SWE-bench Lite instances, the agent resolved **5** and the
agentless baseline **1**. All four discordant instances favoured the agent; there
was no instance the baseline resolved and the agent did not.

**The baseline's 1 of 10 is partly a measurement of plumbing, not of fixing.**
On **4 of its 10** instances it submitted no patch at all, so there was nothing
to grade. The causes are in each row's `notes` and none of them is a wrong fix:

| instance | why nothing was submitted |
|---|---|
| `django__django-15851` | no JSON object in the response |
| `django__django-15814` | the `search` string it emitted does not appear in the file |
| `sympy__sympy-21171` | prompt over the context bound (~51,302 estimated > 50,000); never sent |
| `django__django-12308` | localisation named a file that does not exist in the repository |

So the baseline resolved **1 of the 6** it actually submitted. That is the
honest denominator for its fixing ability, and it narrows the gap the headline
implies: a better-engineered single-shot baseline would submit on all ten, and
nothing here measures how many of those four it would then have resolved. Two of
the four (the absent search string, the missing file) are failures of a
single-shot pipeline with no feedback loop, which is a real disadvantage of the
design rather than a bug in this implementation — but the other two (malformed
JSON, an unchecked prompt length) are implementation gaps that a fairer baseline
would not have. **This is the largest single caveat on the comparison** and it
was undisclosed until an audit on 2026-10-13; it is visible to anyone who opens
the JSONL. `python -m bench.analyze_study` now prints it.

| arm | resolved | model calls | cost |
|---|---|---|---|
| agent | **5 / 10** | 528 | $2.033 |
| agentless | **1 / 10** | 18 | $0.263 |

Total spend for this study including the canary: **$2.4892 over 588 calls**
(main run $2.2959 over 546; canary $0.1933 over 42). Every figure is summed from
`cost_usd` and `model_calls` in the committed result rows by
`python -m bench.analyze_study`, and pinned in `tests/test_study_spend.py`.
No call was unpriced.

> ⚠️ **Correction, 2026-12-28.** These are not the figures this file carried
> between 2026-10-13 and today. The harness read each arm's spend by tag
> *prefix*, and `<instance>:agent` is a prefix of `<instance>:agentless`, so an
> agent row that ran second absorbed the other arm's calls and cost. The row
> sums therefore read $2.7432 over 604, and four agent rows reported 62 model
> calls under a 60-call ceiling — impossible, and the thing that gave it away.
> D48 had read those row sums as truth and replaced the correct $2.4892 over
> 588 with them. The corrected totals above agree with the study machine's
> spend ledger to the cent. See D50.

> **Correction, 2026-10-13.** This line previously read **$2.4892 over 588
> calls**. That pair appears in no data file in this repository and is *lower*
> than the main run alone, so it cannot have been a study-plus-canary total; it
> was almost certainly read off the local SQLite spend ledger, which is not
> committed. The per-arm table above ($2.254 + $0.263 = $2.517) already
> contradicted it. The README asks a reader to re-derive its numbers rather
> than trust them, so this one was going to be caught; it is now derived by
> code and tested.
Model: `claude-haiku-4-5-20251001`, pinned, priced at $1/M input and $5/M output
(LiteLLM 1.103.2's own cost map, which matches Anthropic's published Haiku 4.5
pricing — checked before the run, because a stale price table would bias every
figure here in the same direction).

## Per instance

| instance | agent | agentless | agent stopped by |
|---|---|---|---|
| django__django-15814 | **resolved** | — | budget |
| django__django-13401 | — | — | step limit |
| django__django-15996 | **resolved** | — | budget |
| django__django-15252 | — | — | budget |
| django__django-15851 | **resolved** | — | finished |
| sympy__sympy-21171 | — | — | finished |
| sympy__sympy-20154 | **resolved** | — | finished |
| sympy__sympy-23117 | **resolved** | **resolved** | finished |
| django__django-12308 | — | — | budget |
| django__django-13551 | — | — | finished |

Paired: both 1, agent only 4, agentless only 0, neither 5.

## What this does and does not support

**Exact McNemar on the 4 discordant pairs gives two-sided p = 0.125**, so this is
**not** a significant result at the conventional 0.05 level, and nothing here
should be written up as "significantly better". Ten instances cannot clear that
bar even with a perfect 4–0 split: 2 × 0.5⁴ = 0.125 is the smallest p this design
can produce.

The defensible claim is directional and paired: *the agent resolved 5 of 10
against the baseline's 1, every discordant instance favoured the agent, and the
agent never lost an instance the baseline won — a consistent direction on a
sample too small for a significance claim.*

**Bootstrap CI, computed 2026-10-08.** STUDY_PLAN asked for "a bootstrap CI
over instances (10,000 resamples, instances resampled, seeds kept)" and it was
never computed — no confidence interval of any kind appeared anywhere in this
repository. It is now reproducible from the committed `main.jsonl`:

```
python -m bench.analyze_study          # 10,000 resamples, seed 0
```

| quantity | value |
|---|---|
| paired difference (agent − agentless) | **+0.400** |
| 95% percentile CI, instances resampled | **[+0.100, +0.700]** |
| resamples ≤ 0 | 0.54% |
| exact McNemar two-sided p | 0.125 |

The interval was identical on every seed tried (0, 1, 2, 7, 42, 2026); only the
≤ 0 share moved, between 0.52% and 0.75%.

**That interval excludes zero and the exact test does not reject, so read the
exact test.** The two are not equally trustworthy here. A percentile bootstrap
over 10 pairs is anti-conservative, the statistic is lattice-valued (resampling
10 instances can only move the difference in steps of 0.1, which is why the
bounds are flat across seeds), and the interval ignores the discreteness that
makes 0.125 McNemar's floor. The bootstrap cannot manufacture significance that
the exact paired test denies. It is reported because the plan specified it, and
because a wide interval around +0.400 is the honest summary of n = 10 — not as
a second opinion that upgrades the finding.

`bench/analyze_study.py` also recomputes the headline counts, the 1/4/0/5
contingency and the McNemar p from `main.jsonl`, so every number in this
section can be re-derived rather than trusted.

**Cost-effectiveness, which is the more interesting finding.** The agent cost
**7.7×** the baseline ($2.033 vs $0.263) for 5× the resolutions — $0.41 per
resolution against $0.26. Better outcomes, worse efficiency. The agent spent 1,756
seconds of wall time and 528 calls; the baseline 18 calls.

**How the agent failed.** Of the 5 it did not resolve, **3 were cut off by a
ceiling** (`django-12308` and `django-15252` by the call budget, `django-13401`
by the step limit) and **2 stopped by their own choice with a wrong fix**
(`django-13551`, `sympy-21171`). So the majority of its failures are capacity
rather than reasoning, which is the more useful diagnosis — and it means the
5/10 is a floor set partly by the budget, not a ceiling on the method.

Counting all ten attempts rather than only the failures, a ceiling stopped **5
of 10**: the 60-call budget on 4 and the 60-step limit on 1. Two of those five
resolved anyway (`django-15814`, `django-15996` — both budget), which is why the
failure count and the stop count differ.

> **Correction, 2026-10-13.** This paragraph previously said "**2 hit the step
> ceiling** and **3 stopped by its own choice**", which inverted the split and
> attributed every ceiling stop to the step limit. The `stopped_by` values say
> 4 budget, 1 step limit, 5 finished. The two ceilings were conflated because
> `MAX_STEPS = 60` (`codepilot/agent/loop.py:28`) and `--max-calls 60` are the
> same number while counting different things. Pinned in
> `tests/test_study_spend.py`.

## Deviations from STUDY_PLAN, and why

Three, all deliberate and all recorded here so the write-up matches what ran:

1. **`--backend local`, not `--backend docker --image official`.** The official
   images need about one 4 GB image per instance; the plan's own note (D41) records
   ~200 GB against 176 GB free, and the harness never pulls. Consequence, stated
   plainly: **the absolute resolve rates here are not comparable to published
   SWE-bench Lite leaderboard numbers**, because grading happened in a local venv
   rather than the official image. The *paired* comparison is unaffected — both
   arms ran on identical instances in identical environments.
2. **10 instances, not 20.** See the exclusions below.
3. **`--max-calls 60 --max-cost 0.75`, not `40` and `0.40`.** The canary showed
   the agent exhausting all 40 calls without finishing, which would have made the
   agent look worse than it is for a reason unrelated to its ability. Raising the
   call limit alone would not have helped: at $0.40 the money limit becomes the
   new cutoff on these larger repositories.
   **The agent's own `MAX_STEPS = 60` (`codepilot/agent/loop.py:28`) was left
   alone.** It is a hardcoded product default, not a CLI flag, and editing an
   agent's core loop so it scores better on its own benchmark is tuning for the
   test. It binds on **1 of 10** instances (`django-13401`); the separate
   60-call budget binds on 4 more, so some ceiling stopped 5 of 10. Reported
   rather than removed.

## The 10 exclusions, each with its measured reason

From `instances.sample(20, seed=0)`. Every exclusion was established by the free
gold/empty check (`--arms gold empty`, no model calls, $0), not predicted:

| instance | why excluded |
|---|---|
| astropy__astropy-14995 | compiled extension; the local mount hides what the image builds in place |
| scikit-learn__scikit-learn-11281 | same |
| django__django-11133 | environment fine (P2P 64/64) but the required test fails **even with the official fix** — a `memoryview` behaviour difference under Python 3.12 |
| sympy__sympy-13895 | needs `collections.Mapping`, removed in Python 3.10 |
| pallets__flask-5063 | its `conftest.py` uses `ast.Str`, removed in 3.12; needs Python 3.11 |
| psf__requests-2148 | 2014-era code; the install itself fails on import |
| sphinx-doc__sphinx-7738 | `pkg_resources` gone from setuptools 84; pinning `setuptools<81` fixed that and exposed a further import failure |
| sphinx-doc__sphinx-8627 | same |
| pydata__xarray-4094 | same root cause; after the pin, tests ran (652/862 passing) but the required test still fails — environment not faithful |
| pytest-dev__pytest-7373 | installing pytest's own repo makes it report version `0.1.dev1`, and its `pyproject.toml` demands `minversion = 2.0` |

Only this machine has Python 3.12, which is why the three version-bound instances
cannot be recovered here. `bench/setups-local-attempted.json` holds the recipes
that were tried and did not work, kept so the attempt is not repeated blind.

## Harness validation came first, and it is the reason these numbers mean anything

The gold/empty check submits the instance's own fix (must resolve) and nothing
(must fail), with no model in the loop. **It was run before the paid study and it
caught four defects that would each have produced a confidently wrong result:**

1. **A missing dependency made the first canary score 0 for both arms.** `litellm`
   was declared in `requirements.txt` but the run used an ambient interpreter that
   lacked it. Both arms errored in about a second. Cost: $0.00 — the import failed
   before any API call, which was luck, not design.
2. **No `--setups` flag meant no test dependencies were installed for any
   instance**, so `pytest` itself was missing and every test came back "missing".
3. **Python 3.12 removed `distutils`**, which older Django imports. Three Django
   instances scored 0 of everything until `setuptools` was added to their recipe —
   then 32/32, 20/20 and 56/56. Before-fix evidence is kept in
   `2026-10-05-local-18-nosetuptools.jsonl`.
4. **Two instances' `empty` arm passes 1 of 2 required tests** (django-12308,
   django-13551), so those two are easier than intended. They are kept, because
   both arms are graded identically and resolving still needs all required tests,
   but they are flagged rather than hidden.

The first three all share one signature — **every test reported "missing" or
failing while the arms looked blameless** — and all three would have yielded a
clean-looking 0/10 vs 0/10 at full price.

## Reproducing

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
# free: confirm which instances grade correctly before paying for anything
python -m codepilot.bench.run --instances <ids> --arms gold empty \
  --setups bench/setups-local.json --backend local --out <path>
# the paid study
python -m codepilot.bench.run --instances <the 10 ids above> \
  --arms agent agentless --attempts 1 --seed 0 --model claude-haiku-4-5-20251001 \
  --backend local --max-total-usd 20 --max-cost 0.75 --max-calls 60 \
  --max-prompt-tokens 50000 --max-output-tokens 4096 --compact-at 35000 \
  --setups bench/setups-local.json --response-cache bench/.cache/responses \
  --env-file <a key file OUTSIDE this repo> --out bench/results/haiku-study/main.jsonl
```

The key file is passed with `--env-file` and never exported in the shell: the
repository holds other entry points that would spend an ambient
`ANTHROPIC_API_KEY` outside this study's cap.

## Limitations, stated rather than buried

- **n = 10, one attempt per instance.** No significance claim is available; see
  above. Repeating each instance 3 times would show stability but would not raise
  the instance count, which is the binding constraint.
- **Local grading, so not leaderboard-comparable.** The paired comparison holds;
  the absolute rate does not transfer.
- **Two instances are easier than intended** (the `empty` arm partly passes).
- **Django and sympy only.** The surviving 10 span two codebases, so this does not
  speak to generalisation across project types.
- **A harness ceiling stopped the agent on 5 of 10** — the 60-call budget on 4,
  the 60-step limit on 1. Its true rate at a higher ceiling is unmeasured, and 3
  of its 5 failures were cut off rather than wrong.
- **The baseline submitted no patch on 4 of 10**, so its 1/10 is partly a
  plumbing measurement; it resolved 1 of the 6 it submitted.
