---
name: spend-money
description: The procedure before anything in this repository calls a paid model — harness check, dry runs, canary, and reconciling the provider's bill against the shared ledger. Use before running codepilot.bench.run without --dry-run, before the CLI, web UI or server runs against a real key, before raising a spend cap, when a dry run refuses a design, when a run dies and leaves its lock behind, or whenever asked what a run will cost or what has already been spent.
---

# Spending money

The sequence is in `bench/STUDY_PLAN.md` under **Runbook**. Follow it from
there; it is not copied here, because a second copy would drift.

Know what the tests do and do not cover before trusting those commands.
`tests/test_runbook.py` extracts only the fenced blocks that carry a
`<!-- runbook:NAME -->` marker, and it asserts each begins
`python -m codepilot.bench.run`, so it cannot handle any other command shape.
That covers the harness check, both dry runs, the canary and the main run —
five commands. The rest of the runbook is unchecked: the image-listing
`python -c`, the `docker pull`, the ledger read in step 5, and
`--break-stale-lock` in step 7. The plan's own sentence begins "Every command
below is run exactly as written by `tests/test_runbook.py`, against a fake
model client, …" — the rest of it describes what the test checks, and does not
rescue the word *every*. Two of
those unchecked commands are reproduced below, so read them before running
them.

This skill is the part no document enforces: what the caps do not cover, when
to stop, and the things that look like faults and are not.

## The caps, and which layer each one binds

* **`PROJECT_MAX_USD = 20.0`** in `codepilot/bench/run.py` is a hard maximum.
  A paid run with `--max-total-usd` above $20 is refused outright, exit 2. You
  cannot raise the cap past it by passing a bigger number.
* **The ledger** reserves every request at its worst case *before* sending it,
  inside one transaction, so the recorded total can never pass the cap.
* **`Budget`** enforces three per-attempt caps and only three —
  `max_usd` (`--max-cost`), `max_turns` (`--max-calls`) and `max_tokens`
  (`--max-tokens`). This layer is *post-hoc*: it records actual spend and then
  raises, so a single attempt can overshoot `--max-cost`. The loop checks the
  budget once per step and two billed calls can follow — a compaction summary
  and the step's own request — so the overshoot is up to **two** calls, which
  is what `estimate.worst_case_design` models. Its `spent_usd` is a lower
  bound whenever a call could not be priced.
* **`--max-prompt-tokens` is not a `Budget` cap and is not post-hoc.** It is an
  `LLMClient` attribute checked *before the request leaves*: the prompt is
  estimated and, if it is over, the call is refused with "not sent". That is
  the mechanism behind one of the study's baseline non-submissions.
* **`--max-output-tokens` is not a cap at all.** It is passed through as each
  request's `max_tokens`, governing reply length in both arms. Nothing
  enforces it as a ceiling, because there is nothing to enforce.

Two of these were wrong in an earlier version of this file, which attributed
all five to `Budget` and called the prompt bound post-hoc when it is the one
check that happens first (D50).

So "reserved before it is sent" is true of the ledger, not of every cap.

## The cap is not the bill

`--max-total-usd` bounds what the **ledger records**, not what the provider
charges: LiteLLM's transport-level reconnect can bill a request the ledger
records once. The plan states the consequence before the study — expected spend
about $1.54, and in the stated worst case, if *every* call double-billed, a
bill near **$33** against the $20 cap, which is over this repository's $25
share though inside the $50 total. D41 bounds the realistic case at one extra
call per occurrence, so $33 is the tail, not the expectation.

There is no code fix for this gap; D41 closes it as "not closable without
patching LiteLLM". The mitigation is procedural and therefore yours:

* Read the provider's own usage page after the canary, and again after the
  first two or three instances of the main run.
* Compare it with the ledger for the same window:

```bash
python -c "from codepilot.llm import Ledger; l=Ledger.default(); print(l.path); print('ledger total $%.4f' % l.total_usd())"
```

* If the provider's figure runs ahead of the ledger's by more than a rounding
  difference, **stop the run and report the divergence before spending
  anything more.**

## A dry run that refuses is usually right

The ledger is cumulative, lives at `~/.sop_eval/codepilot_swe/` and is shared
by every checkout on the machine — deliberately, so running from a second
checkout cannot start a fresh $0 total. It uses `Path.home()` rather than
`%LOCALAPPDATA%` because that variable is routinely set per-process; D45
records that reading it at import would have given a fresh $0 ledger, with the
canary's spend forgotten and the main run handed the whole cap again, and would
have moved the lock beside it so two paid runs could overlap. That was caught
before it cost anything — the old location held no rows.

The consequence for anyone following the runbook today: a dry run prices the
design, adds what the ledger already holds, and refuses if the sum exceeds the
cap. Verified on this machine, where the ledger holds $2.4892:

* the $1-capped canary dry run prices at $0.83, prints
  `! exceeds --max-total-usd $1.00: refusing`, and exits 2;
* the $20-capped main dry run prices at $16.50, totals $18.99 with the ledger,
  and exits 0.

So the runbook's "both must exit 0" does not hold once the study has been paid
for, and that is the control working.

**Do not raise the cap to make it pass.** Either you intend to spend beyond
what has already been spent, in which case choose that number deliberately and
stay under the $20 hard maximum, or you are re-running something already paid
for — see the next section, which is not the free lunch it looks like.

## `--response-cache` only helps if the cache still exists

A cache *hit* costs nothing: it returns a reply at `cost_usd` zero with no
reservation. But the key is a hash over the request parameters, so any change
to the prompt, the tool schemas, the model or `--max-output-tokens` misses —
and **a miss falls through and pays full price.** The spend caps are *not* in
the key: `--max-cost`, `--max-total-usd`, `--max-calls` and
`--max-prompt-tokens` never reach the request, so changing any of them is a
cache hit, not a miss.

`bench/.cache/` is gitignored and does not exist in this checkout. The study's
cache is gone. So on this machine `--response-cache` buys nothing today, and
re-running a paid instance would cost again. Check the directory exists before
relying on it.

## The ledger is not the result

The ledger answers "may I spend more?". The committed JSONL answers "what did
this cost?". They are different numbers and not interchangeable.

Confusing them has already produced a published error **in both directions**,
and the second one is the more instructive.

D48 found **$2.4892 over 588 calls** published in three documents and could not
reproduce it from the result rows, which summed to $2.7432 over 604. It
reasoned that the figure had been "almost certainly read off the local SQLite
spend ledger, which is not in the repository", and replaced it with the row
sums.

The ledger figure was right. The rows were inflated: each arm's spend was read
by tag *prefix*, and `<instance>:agent` is a prefix of
`<instance>:agentless`, so an agent row that ran second absorbed the other
arm's calls and cost. Four agent rows reported 62 model calls under a 60-call
ceiling. D48 took an unreproducible-but-correct number and replaced it with a
reproducible-but-wrong one, then pinned the wrong one with tests (D50).

The lesson is not "trust the ledger". It is that **"I cannot reproduce this"
and "this is wrong" are different findings**, and the gap between them is
where you check the measuring instrument rather than the measurement. A figure
that disagrees with your derivation may be telling you your derivation is
broken. Look for an impossibility — a count above its own ceiling — before you
conclude the document is at fault.

Any number that will be published still comes out of
`python -m bench.analyze_study`, never out of the ledger; `analyze_study` now
subtracts the double-counted spend and agrees with the ledger to the cent. See
the `re-derive-numbers` skill.

## When a run dies

```bash
python -m codepilot.bench.run --break-stale-lock
```

Removes the lock only if its holder is not running, and kills nothing — it
refuses with `RunLocked` if the process is alive, so it is safe to try. Ctrl-C
releases the lock on the way out.

A request left unsettled by a crash keeps its worst-case charge, so after a
crash the ledger over-states that run rather than under-stating it. That is
only true of this mechanism: the double-billing gap above runs the other way,
and nothing makes the ledger a conservative bound overall.

## Before you spend anything

* The harness check has run and passed, free and with no model: every gold
  patch resolves and every empty patch leaves its FAIL_TO_PASS tests failing.
  Instances that fail are excluded and listed, not fixed during the study.
* The dry runs have been read — exit 0, or a refusal you have understood
  rather than overridden.
* The images are pulled; the harness never pulls them for you, and they run
  about 4 GB each.
* The canary has run at a $1 cap and you have read every row and the ledger
  before going further.
* You know the expected cost *and* the stated worst case, and whoever is paying
  has agreed to the worst case.

## What has not been verified here

The free path — harness check, dry runs, `--break-stale-lock`, the ledger read
— is exercised and the figures above came from running it. The paid path
cannot be exercised without spending real money, so the reconciliation
procedure is written from the plan's account of the double-billing gap and has
never been watched working against a live divergence. The claim that LiteLLM's
reconnect can double-bill is the repository's, not something confirmed against
the installed LiteLLM here. If you are the first to see the provider's figure
run ahead of the ledger, record what actually happened in
`docs/MERGE_DECISIONS.md`.
