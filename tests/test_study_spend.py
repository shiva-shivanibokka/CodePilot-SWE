"""Spend, call counts and stop reasons must come out of the committed JSONL.

The README promises that every number in it can be re-derived rather than
trusted. Three classes of number in the study write-up were not: the total
spend and call count (quoted as $2.4892 over 588 calls, which the committed
data does not produce and which was almost certainly read off a local SQLite
ledger that is not in this repository), the stop-reason counts, and the
baseline's submission rate.

So they are derived here, from `bench/results/haiku-study/*.jsonl` only, and
pinned. If the data is ever re-run these tests fail loudly rather than letting
the prose drift.
"""
from __future__ import annotations

from pathlib import Path

from bench.analyze_study import (
    CANARY,
    STUDY,
    failure_breakdown,
    load_rows,
    spend,
    stop_reasons,
    submission_failures,
)

ROOT = Path(__file__).resolve().parents[1]


def test_the_main_run_cost_and_call_count_are_what_the_jsonl_says():
    s = spend(load_rows(STUDY))
    assert s["calls"] == 560
    assert round(s["usd"], 4) == 2.5165
    # The per-arm figures the README's table already quotes, which were right.
    assert s["by_arm"]["agent"]["calls"] == 542
    assert round(s["by_arm"]["agent"]["usd"], 3) == 2.254
    assert s["by_arm"]["agentless"]["calls"] == 18
    assert round(s["by_arm"]["agentless"]["usd"], 3) == 0.263


def test_the_canary_cost_and_call_count_are_what_the_jsonl_says():
    s = spend(load_rows(CANARY))
    assert s["calls"] == 44
    assert round(s["usd"], 4) == 0.2267


def test_the_study_total_including_the_canary_is_2_7432_over_604_calls():
    """The figure the write-up must quote.

    $2.4892 over 588 calls appears in no data file in this repository, and is
    lower than the main run alone ($2.5165), so it cannot be a superset total.
    """
    s = spend(load_rows(STUDY) + load_rows(CANARY))
    assert s["calls"] == 604
    assert round(s["usd"], 4) == 2.7432


def test_the_arms_sum_to_the_main_total():
    """Guards the inconsistency that gave the error away.

    The README's per-arm cost table summed to $2.517 while its own headline
    said $2.4892.
    """
    s = spend(load_rows(STUDY))
    assert round(sum(a["usd"] for a in s["by_arm"].values()), 4) == round(s["usd"], 4)


def test_no_call_in_the_study_was_unpriced():
    """A priced total only means something if nothing was left out of it."""
    for rows in (load_rows(STUDY), load_rows(CANARY)):
        assert sum(r.get("unpriced_calls") or 0 for r in rows) == 0
        assert sum(r.get("unsettled_worst_usd") or 0 for r in rows) == 0


def test_the_agent_stop_reasons_are_four_budget_one_step_limit_five_finished():
    """The step ceiling binds on one instance, not two.

    MAX_STEPS = 60 (loop.py) and the call budget (--max-calls 60) are both 60,
    which is how they came to be conflated in the write-up. They are distinct
    stops and the data labels them separately.
    """
    assert stop_reasons(load_rows(STUDY), arm="agent") == {
        "budget": 4,
        "step limit": 1,
        "finished": 5,
    }


def test_a_ceiling_stopped_five_of_ten_agent_attempts():
    reasons = stop_reasons(load_rows(STUDY), arm="agent")
    assert reasons["budget"] + reasons["step limit"] == 5


def test_the_failure_split_is_three_ceiling_stopped_and_two_by_choice():
    """Not two and three, which is what RESULTS.md said."""
    b = failure_breakdown(load_rows(STUDY), arm="agent")
    assert b["unresolved"] == 5
    assert b["ceiling"] == 3
    assert b["by_choice"] == 2
    assert sorted(b["ceiling_ids"]) == [
        "django__django-12308",
        "django__django-13401",
        "django__django-15252",
    ]
    assert sorted(b["by_choice_ids"]) == [
        "django__django-13551",
        "sympy__sympy-21171",
    ]


def test_the_baseline_submitted_nothing_on_four_of_its_ten_instances():
    """The undisclosed one: 1-of-10 is partly a plumbing measurement.

    Each of the four produced no patch at all, for a reason recorded in the
    row's own notes.
    """
    f = submission_failures(load_rows(STUDY), arm="agentless")
    assert len(f) == 4
    assert sorted(f) == [
        "django__django-12308",
        "django__django-15814",
        "django__django-15851",
        "sympy__sympy-21171",
    ]


def test_every_baseline_non_submission_has_a_recorded_cause():
    rows = {r["instance_id"]: r for r in load_rows(STUDY) if r["arm"] == "agentless"}
    for iid in submission_failures(load_rows(STUDY), arm="agentless"):
        assert rows[iid].get("notes"), f"{iid} has no recorded cause"
        assert not rows[iid].get("diff")


def test_the_baseline_resolved_one_of_the_six_it_actually_submitted():
    rows = [r for r in load_rows(STUDY) if r["arm"] == "agentless"]
    submitted = [r for r in rows if r.get("submitted")]
    assert len(submitted) == 6
    assert sum(1 for r in submitted if r.get("resolved")) == 1
