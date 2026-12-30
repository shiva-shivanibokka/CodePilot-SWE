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
    graded_denominator,
    load_rows,
    not_graded,
    spend,
    stop_reasons,
    submission_failures,
)

ROOT = Path(__file__).resolve().parents[1]


def test_the_main_run_cost_and_call_count_are_what_the_jsonl_says():
    s = spend(load_rows(STUDY))
    assert s["calls"] == 546
    assert round(s["usd"], 4) == 2.2959
    assert s["by_arm"]["agent"]["calls"] == 528
    assert round(s["by_arm"]["agent"]["usd"], 4) == 2.0329
    assert s["by_arm"]["agentless"]["calls"] == 18
    assert round(s["by_arm"]["agentless"]["usd"], 3) == 0.263


def test_the_canary_cost_and_call_count_are_what_the_jsonl_says():
    s = spend(load_rows(CANARY))
    assert s["calls"] == 42
    assert round(s["usd"], 4) == 0.1933


def test_the_study_total_including_the_canary_is_2_4892_over_588_calls():
    """The figure the write-up must quote, and the one D48 removed.

    The raw rows sum to $2.7432 over 604, but 16 of those calls and $0.2540 of
    that cost are the agentless arm counted a second time inside an agent row
    (see `absorbed`). D48 read the row sums as truth and replaced the correct
    $2.4892 over 588 with them; the spend ledger on the machine that ran the
    study holds exactly 588 settled rows totalling $2.4892 (D50).
    """
    s = spend(load_rows(STUDY) + load_rows(CANARY))
    assert s["calls"] == 588
    assert round(s["usd"], 4) == 2.4892


def test_four_agent_rows_report_more_calls_than_the_ceiling_allowed():
    """The signature of the bug, kept as the thing that gave it away.

    `max_calls` was 60. A row reporting 62 is arithmetically impossible unless
    something else was added to it, and every such row is an instance where the
    agentless arm ran first.
    """
    import json

    over = [
        row
        for row in (
            json.loads(x) for x in STUDY.read_text(encoding="utf-8").splitlines() if x.strip()
        )
        if row.get("arm") == "agent" and (row.get("model_calls") or 0) > 60
    ]
    assert len(over) == 4
    assert all((row.get("arm_order") or [None])[0] == "agentless" for row in over)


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


# ------------------------------------------------- the tag-collision bug (D50)


def test_one_arms_tag_is_a_prefix_of_the_others():
    """The shape of the bug, stated so it cannot come back quietly.

    `<instance>:agent` is a prefix of `<instance>:agentless`. A prefix read of
    the agent arm therefore absorbed the agentless arm's spend whenever the
    agentless arm had already run, which inflated the published study totals
    by 16 calls and $0.2540.
    """
    assert "django__django-15814:agentless".startswith("django__django-15814:agent")


def test_an_exact_tag_read_does_not_absorb_the_other_arm():
    from codepilot.llm import LLMClient, TagSpend, Usage

    client = LLMClient.__new__(LLMClient)
    client._spend = {
        "i:agent": TagSpend(usage=Usage(), cost_usd=0.30, calls=3),
        "i:agentless": TagSpend(usage=Usage(), cost_usd=0.20, calls=2),
    }

    exact = client.spent("i:agent", exact=True)
    assert (exact.calls, round(exact.cost_usd, 4)) == (3, 0.30), "the agent arm alone"

    whole = client.spent("i:")
    assert (whole.calls, round(whole.cost_usd, 4)) == (5, 0.50), "both arms, by design"

    absorbed = client.spent("i:agent")
    assert absorbed.calls == 5, "the prefix read is what produced the inflated figures"


def test_an_instance_that_was_submitted_but_never_graded_is_reported():
    """
    The agent submitted a patch on all ten instances and was graded on nine:
    on django-13401 every source change was dropped, so there was nothing to
    apply. That instance counts toward neither resolved nor unresolved on the
    merits, which quietly shrinks the denominator the rate is read against.

    `submission_failures` cannot see it -- that function only finds an arm
    that produced NO patch, and the write-up disclosed only the baseline's
    four of those. This is the other failure mode, and it went unreported.
    """
    rows = load_rows(STUDY)

    missed = not_graded(rows, arm="agent")
    assert [iid for iid, _ in missed] == ["django__django-13401"]
    assert "dropped" in missed[0][1], "the cause must survive into the report"

    # The arm whose non-submissions WERE disclosed has none of this kind:
    # it never submitted those four at all.
    assert not_graded(rows, arm="agentless") == []


def test_each_arms_graded_denominator_is_the_one_the_writeup_states():
    """Pins the two numbers README now carries, against the data itself."""
    assert graded_denominator(load_rows(STUDY), arm="agent") == (9, 10)
    assert graded_denominator(load_rows(STUDY), arm="agentless") == (6, 10)
