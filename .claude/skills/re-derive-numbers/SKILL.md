---
name: re-derive-numbers
description: Re-derive any study figure from the committed JSONL before publishing, changing or quoting it, and reconcile every file that carries it. Use before editing a result, cost, call count, resolve rate, p-value, confidence interval, stop-reason count or submission rate anywhere in this repository — README.md, bench/STUDY_PLAN.md, RESULTS.md, the replay page and its generated data, CLAUDE.md, or the tests that pin those figures — and whenever asked whether a published number is right.
---

# Re-derive the number

Never restate a figure from analysis, from a commit message, or from memory.
Recompute it from the committed data, then make every file that carries it
agree.

This exists because the repository was caught. D48 in
`docs/MERGE_DECISIONS.md` records an external audit that checked the study
write-up against the committed JSONL rather than against the prose, and found
four things: a spend total that three documents agreed on and the result rows
did not add up to, a step ceiling that was miscounted because every harness
stop was attributed to it, an inverted failure split, and a baseline whose
failure to submit anything on four of its ten instances was not disclosed. D44
records an earlier drift — a test count where the decision log and the README
disagreed and neither was current.

## Re-derive it

```bash
python -m bench.analyze_study
```

Reads only committed data, calls no model, spends nothing. It prints per-arm
and total spend and call counts, the resolve rates, the contingency table, the
paired difference, the exact McNemar p-value, the bootstrap interval, the
agent's stop reasons, and the instances where the baseline submitted no patch.
The seed is fixed and the paired instance list sorted, so two runs print the
same bytes.

If the figure you want is not in that output, derive it from
`bench/results/haiku-study/*.jsonl` directly, and consider whether it belongs in
`bench/analyze_study.py` so the next person does not hand-roll it either.

## Then reconcile every file that carries it

Finding the figure in the file you happen to be editing is not the job. The
audit's first finding was one number wrong in three documents at once. Search
the tracked tree for the old value and the new one:

```bash
git grep -n "<the figure>"
```

Use `git grep`, not `grep -r`. It searches tracked files of every extension and
skips `.venv/`, which otherwise supplies far more matches than the repository
does.

What carries figures, and how each one goes stale:

* `README.md` — the headline table and the caveats around it
* `bench/results/haiku-study/RESULTS.md` — the study's own write-up
* `bench/STUDY_PLAN.md` — what was committed to before the run
* `replay/public/index.html` — the public-facing copy, which carried the
  inverted failure split and was corrected in the same pass as RESULTS.md
* `CLAUDE.md` — summarises the audit's four findings, so it drifts when the
  account of them changes
* `tests/test_study_spend.py`, `tests/test_analyze_study.py` — these hardcode
  the figures deliberately and fail loudly when the data moves. That is the
  design: they are the alarm, not a carrier to quietly update. Make them agree
  only after you have satisfied yourself the new figure is right.
* `docs/MERGE_DECISIONS.md` — but see the trap below

The drift figures are a second family, derived differently from the **same
file**: `python -m bench.drift` reads `bench/results/haiku-study/main.jsonl`,
just as `analyze_study` does. It re-derives them and `tests/test_drift.py`
pins them; they appear in `bench/drift.py`'s own docstring and in D49. An
earlier version of this line said they were insulated from the study data and
would not move with it. They would: change that JSONL and the tool-call count,
the repeat count and the per-attempt figures all change, and the drift tests
fail alongside the study ones. Reconcile both families after any study change.

These two skill files are carriers too. `spend-money` quotes the study and
canary totals and D48's superseded figure; this file quotes `p = 0.1250`. The
list above omitted them, which is the very failure this skill exists to catch
(D50).

## Regenerate the replay data, which no test covers

```bash
python replay/build_data.py
```

Everything under `replay/public/data/` is generated from
`bench/results/haiku-study/main.jsonl`, and `replay/README.md` says to run this
after any change to the study — nothing there is written by hand. No test and
no CI step references `build_data.py` or `public/data`, so a stale manifest is
exactly as invisible as stale prose, and the HTML beside it can be correct
while the data it loads is not.

## The trap: the decision log records wrong numbers on purpose

D48 quotes the superseded figures as part of the finding — it names the three
documents that said **$2.4892 over 588 calls** and then shows what summing the
result rows actually gives. That is the audit trail. Correcting those
quotations destroys the record of what was wrong, which is the only reason the
entry exists. A figure inside a decision-log entry is history; leave it. The
same goes for any entry recording a first attempt and why it failed.

## What the tests do and do not cover

`tests/test_study_spend.py` derives the spend, the call counts, the stop
reasons, the failure split and the submission failures from the JSONL and pins
them. `tests/test_analyze_study.py` pins the paired counts, the contingency,
the McNemar function and the bootstrap interval. Re-running the study fails
those loudly instead of letting the derivation drift.

What nothing pins is the prose, with one exception added after this skill
failed at its own job. `tests/test_readme_claims.py` now reads the README's
`pytest -q` comment and compares it to what pytest collects, because that one
number drifted three times: once before this skill existed, and twice in a
single session *after* the paragraph below was written. Knowing a number is
unpinned does not stop it drifting; pinning it does. When a figure can be
derived by a command, prefer a test that runs the command over a reminder to
run it by hand.

Beyond that, no test or CI step reads `README.md`,
`RESULTS.md` or the replay page at all. `tests/test_runbook.py` does read
`bench/STUDY_PLAN.md`, but only to extract the fenced commands after each
`<!-- runbook:NAME -->` marker and check their flags against code constants —
it never compares a figure in prose against derived data. So a document can
drift from the data while the whole suite stays green, and closing that gap is
this skill's whole job. A green run is not evidence that a published figure is
right.

## Before you call it done

* The figure came out of a command you ran in this session, not out of a
  document.
* Every file that carries it now agrees, decision-log history excepted, and
  `replay/public/data/` has been regenerated if the study data moved.
* N, the date and the model are stated beside it, and the raw results file is
  linked — `CODEPILOT.md` has the full rule.
* If the exact test and the bootstrap interval disagree, the exact test
  governs. They do disagree in this study: p = 0.1250 does not reject while
  the 95% interval excludes zero. Do not publish the interval as the result.
* If it is a comparison, the caveat is stated before the result, not after it.
* `pytest -q tests/test_study_spend.py tests/test_analyze_study.py` passes.
