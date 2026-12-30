"""Paired statistics for the funded agent-vs-agentless study.

STUDY_PLAN specifies "a bootstrap CI over instances (10,000 resamples,
instances resampled, seeds kept)". That was never computed: no confidence
interval of any kind appeared anywhere in this repository, only the exact
McNemar p-value. This script computes both from the committed
`bench/results/haiku-study/main.jsonl`, so neither number has to be taken on
trust or recomputed by hand.

It reads only committed data, calls no model, and spends nothing.

    python -m bench.analyze_study

Determinism: the resampling seed is fixed (--seed, default 0) and the
instance order is sorted, so repeated runs give identical intervals.

A note on what the interval can mean at n = 10. The bootstrap resamples 10
instances, so the resolve-rate difference can only land on multiples of 0.1 and
the interval is wide by construction. It is reported because the plan asked for
it and because a wide interval is the honest summary of this sample size -- not
because it adds precision.
"""

from __future__ import annotations

import argparse
import json
from math import comb
from pathlib import Path

STUDY = Path(__file__).resolve().parent / "results" / "haiku-study" / "main.jsonl"
CANARY = Path(__file__).resolve().parent / "results" / "haiku-study" / "canary.jsonl"

# A stop the harness imposed, as opposed to the agent deciding it was done.
# MAX_STEPS (loop.py:28) and the --max-calls budget are both 60, which is how
# these two came to be reported as one number; they are separate stops.
CEILINGS = frozenset({"budget", "step limit"})

#: The two arms being compared. The harness also writes rows tagged
#: `environment` and `aborted`, which carry an `instance_id` and an `arm` and
#: so used to pass the "is this a result?" filter (D50).
ARMS = frozenset({"agent", "agentless"})


def load_rows(path: Path) -> list[dict]:
    """Result rows only, skipping the run's configuration header line."""
    rows = []
    run = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if not row.get("instance_id") or row.get("arm") not in ARMS:
            # A configuration header starts a new run. `bench.run` appends, so
            # one file can hold several, and the arms have to be paired within
            # a run rather than across the file (D50).
            if row.get("arm") == "config":
                run += 1
            continue
        rows.append({**row, "_run": run})
    return rows


def _stops(row: dict) -> list[str]:
    """`stopped_by` is per attempt, so it is a list even at one attempt each."""
    sb = row.get("stopped_by")
    if sb is None:
        return []
    return list(sb) if isinstance(sb, list) else [sb]


def absorbed(rows: list[dict]) -> dict[str, dict]:
    """Per instance, the agentless spend an agent row double-counted.

    The harness read each arm's spend by tag *prefix*, and `<instance>:agent`
    is a prefix of `<instance>:agentless`. So an agent row that ran after the
    agentless arm absorbed its calls, cost and tokens (D50). The signature is
    unmistakable: four agent rows in this study report 62 model calls under a
    60-call ceiling.

    The subtraction is exact, not an estimate -- the absorbed amount is the
    agentless row of the same instance, which is recorded correctly -- and the
    corrected total agrees with the spend ledger to the cent.

    `spent(..., exact=True)` fixes the cause. This repairs the rows already
    written, which no rerun can revisit without paying for the study again.

    Keyed by (run, instance): a results file can hold more than one run, and
    only the agent row of the *same* run absorbed that run's agentless spend.
    """
    by_run: dict[tuple, dict[str, dict]] = {}
    for row in rows:
        if row.get("arm") in ARMS:
            key = (row.get("_run", 0), row["instance_id"])
            by_run.setdefault(key, {})[row["arm"]] = row
    out: dict[tuple, dict] = {}
    for key, arms in by_run.items():
        agent, agentless = arms.get("agent"), arms.get("agentless")
        if agent and agentless and (agent.get("arm_order") or [None])[0] == "agentless":
            out[key] = agentless
    return out


def spend(rows: list[dict]) -> dict:
    """Priced spend and model calls, totalled and split by arm.

    Every figure comes from the rows' own `cost_usd` and `model_calls`, with
    the double-counted agentless spend removed (see `absorbed`). Nothing is
    read from a ledger, a log or an environment outside this repository.
    """
    out = {"usd": 0.0, "calls": 0, "by_arm": {}}
    double = absorbed(rows)
    for row in rows:
        arm = row["arm"]
        a = out["by_arm"].setdefault(arm, {"usd": 0.0, "calls": 0, "n": 0})
        usd = row.get("cost_usd") or 0.0
        calls = row.get("model_calls") or 0
        key = (row.get("_run", 0), row["instance_id"])
        if arm == "agent" and key in double:
            other = double[key]
            usd -= other.get("cost_usd") or 0.0
            calls -= other.get("model_calls") or 0
        a["usd"] += usd
        a["calls"] += calls
        a["n"] += 1
        out["usd"] += usd
        out["calls"] += calls
    return out


def stop_reasons(rows: list[dict], *, arm: str) -> dict[str, int]:
    """How each attempt in `arm` ended, counted per attempt."""
    tally: dict[str, int] = {}
    for row in rows:
        if row["arm"] != arm:
            continue
        for s in _stops(row):
            tally[s] = tally.get(s, 0) + 1
    return tally


def failure_breakdown(rows: list[dict], *, arm: str) -> dict:
    """Of the attempts that did not resolve, which ran out and which gave up.

    A failure that hit a ceiling says nothing about the agent's reasoning --
    it was cut off. A failure that stopped itself submitted a wrong fix it
    believed in. Reporting them together loses the only useful distinction.
    """
    ceiling_ids, choice_ids = [], []
    for row in rows:
        if row["arm"] != arm or row.get("resolved"):
            continue
        if CEILINGS & set(_stops(row)):
            ceiling_ids.append(row["instance_id"])
        else:
            choice_ids.append(row["instance_id"])
    return {
        "unresolved": len(ceiling_ids) + len(choice_ids),
        "ceiling": len(ceiling_ids),
        "by_choice": len(choice_ids),
        "ceiling_ids": ceiling_ids,
        "by_choice_ids": choice_ids,
    }


def submission_failures(rows: list[dict], *, arm: str) -> list[str]:
    """Instances where the arm produced no patch at all.

    These are not losses on the merits: nothing was graded, because nothing was
    submitted. A resolve rate that includes them is part plumbing measurement.
    """
    return [row["instance_id"] for row in rows if row["arm"] == arm and not row.get("submitted")]


def not_graded(rows: list[dict], *, arm: str) -> list[tuple[str, str]]:
    """Instances the arm submitted a patch for that were never graded.

    `submission_failures` above only sees an arm that produced NO patch. An
    arm can also submit a patch and still not be graded -- if every source
    change in it is dropped, there is nothing to apply, and `grade.applied`
    comes back false. That instance counts toward neither resolved nor
    unresolved-on-the-merits, so it silently shrinks the denominator.

    This existed in the study and went unreported: the agent submitted on all
    ten instances and was graded on nine. Only the baseline's four
    no-patch instances were disclosed, which is the other failure mode.
    """
    out = []
    for row in rows:
        if row["arm"] != arm or not row.get("submitted"):
            continue
        grade = row.get("grade") or {}
        if not grade.get("applied"):
            out.append((row["instance_id"], grade.get("detail") or "(no cause recorded)"))
    return out


def graded_denominator(rows: list[dict], *, arm: str) -> tuple[int, int]:
    """(graded, attempted) for an arm -- the denominator a rate should carry."""
    attempted = sum(1 for r in rows if r["arm"] == arm)
    graded = sum(1 for r in rows if r["arm"] == arm and (r.get("grade") or {}).get("applied"))
    return graded, attempted


def load_pairs(path: Path) -> dict[str, dict[str, bool]]:
    """{instance_id: {arm: resolved}} from the study's result rows.

    The first line of the file is the run's configuration header and carries no
    `instance_id`; rows without one are skipped rather than assumed to be
    results.
    """
    pairs: dict[str, dict[str, bool]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        iid, arm = row.get("instance_id"), row.get("arm")
        if not iid or arm not in ARMS:
            continue
        if row.get("infra_error"):
            # The harness's own rule: "an outage is not a result, and it is
            # excluded from scoring". `resolved` is forced False on these
            # rows, so counting them entered an outage into the paired test as
            # a loss (D50). A later row for the same arm supersedes it.
            pairs.setdefault(iid, {}).pop(arm, None)
            continue
        pairs.setdefault(iid, {})[arm] = bool(row.get("resolved"))
    return {iid: arms for iid, arms in pairs.items() if arms}


def exact_mcnemar_two_sided(b: int, c: int) -> float:
    """Exact two-sided McNemar on the discordant pairs.

    Under H0 each discordant pair favours either arm with probability 0.5, so
    the count is Binomial(n = b + c, 0.5). The two-sided exact p is the total
    probability of outcomes at least as extreme as the observed split.
    """
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(comb(n, i) for i in range(0, k + 1)) * 0.5**n
    return min(1.0, 2.0 * tail)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resamples", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--path", type=Path, default=STUDY)
    args = ap.parse_args()

    pairs = load_pairs(args.path)
    ids = sorted(i for i, v in pairs.items() if "agent" in v and "agentless" in v)
    if not ids:
        print("no paired instances found")
        return 1

    agent = [pairs[i]["agent"] for i in ids]
    agentless = [pairs[i]["agentless"] for i in ids]
    n = len(ids)

    both = sum(1 for a, b in zip(agent, agentless, strict=True) if a and b)
    agent_only = sum(1 for a, b in zip(agent, agentless, strict=True) if a and not b)
    less_only = sum(1 for a, b in zip(agent, agentless, strict=True) if b and not a)
    neither = sum(1 for a, b in zip(agent, agentless, strict=True) if not a and not b)

    ra, rl = sum(agent) / n, sum(agentless) / n
    diff = ra - rl
    p = exact_mcnemar_two_sided(agent_only, less_only)

    # Bootstrap over instances. Pure-stdlib Mersenne Twister, seeded, so the
    # interval reproduces without numpy.
    import random

    rng = random.Random(args.seed)
    diffs = []
    for _ in range(args.resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        da = sum(agent[j] for j in idx) / n
        dl = sum(agentless[j] for j in idx) / n
        diffs.append(da - dl)
    diffs.sort()

    def pct(q: float) -> float:
        # Nearest-rank percentile; adequate here and free of interpolation
        # assumptions on a lattice-valued statistic.
        pos = min(len(diffs) - 1, max(0, int(round(q * (len(diffs) - 1)))))
        return diffs[pos]

    lo, hi = pct(0.025), pct(0.975)

    print(f"instances (paired): {n}")
    print(f"agent resolved:     {sum(agent)}/{n}  ({ra:.3f})")
    print(f"agentless resolved: {sum(agentless)}/{n}  ({rl:.3f})")
    print(
        f"contingency: both {both}, agent only {agent_only}, "
        f"agentless only {less_only}, neither {neither}"
    )
    print(f"paired difference (agent - agentless): {diff:+.3f}")
    print(
        f"exact McNemar two-sided p = {p:.4f}  "
        f"(smallest attainable with {agent_only + less_only} discordant "
        f"pairs: {exact_mcnemar_two_sided(agent_only + less_only, 0):.4f})"
    )
    print(f"bootstrap {args.resamples} resamples, seed {args.seed}, instances resampled")
    print(f"  95% percentile CI for the difference: [{lo:+.3f}, {hi:+.3f}]")
    print(f"  share of resamples <= 0: {sum(1 for d in diffs if d <= 0) / len(diffs):.4f}")

    # --- spend, stops and submissions, all from the same committed rows -----
    rows = load_rows(args.path)
    canary_rows = load_rows(CANARY) if CANARY.exists() else []
    main_s = spend(rows)

    print()
    print("spend (from cost_usd and model_calls in the result rows):")
    for arm in sorted(main_s["by_arm"]):
        a = main_s["by_arm"][arm]
        print(f"  {arm:10s} ${a['usd']:.4f} over {a['calls']} calls ({a['n']} instances)")
    print(f"  main run   ${main_s['usd']:.4f} over {main_s['calls']} calls")
    if canary_rows:
        c = spend(canary_rows)
        print(f"  canary     ${c['usd']:.4f} over {c['calls']} calls")
        both = spend(rows + canary_rows)
        print(f"  TOTAL      ${both['usd']:.4f} over {both['calls']} calls (study + canary)")
    unpriced = sum(r.get("unpriced_calls") or 0 for r in rows + canary_rows)
    print(f"  unpriced calls: {unpriced}")

    print()
    print("agent stops (per attempt):")
    for reason, k in sorted(stop_reasons(rows, arm="agent").items()):
        kind = "harness ceiling" if reason in CEILINGS else "agent's own choice"
        print(f"  {reason:12s} {k:2d}   ({kind})")
    fb = failure_breakdown(rows, arm="agent")
    print(
        f"  of {fb['unresolved']} unresolved: {fb['ceiling']} cut off by a "
        f"ceiling, {fb['by_choice']} stopped by choice"
    )

    print()
    for arm in ("agent", "agentless"):
        graded, attempted = graded_denominator(rows, arm=arm)
        print(f"{arm} was graded on {graded} of {attempted} instances")
        for iid, detail in not_graded(rows, arm=arm):
            print(f"  submitted but not graded: {iid} -- {detail}")

    nosub = submission_failures(rows, arm="agentless")
    print()
    print(
        f"baseline produced no patch on {len(nosub)} of "
        f"{sum(1 for r in rows if r['arm'] == 'agentless')} instances:"
    )
    by_id = {r["instance_id"]: r for r in rows if r["arm"] == "agentless"}
    for iid in nosub:
        note = by_id[iid].get("notes") or ["(no cause recorded)"]
        first = note[0] if isinstance(note, list) else note
        print(f"  {iid:30s} {first}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
