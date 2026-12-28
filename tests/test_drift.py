"""The repeated-read measurement, pinned against the committed study.

These figures come from `bench/results/haiku-study/main.jsonl`, which is
committed and does not change. A failure here means either the measurement
changed or the results file did -- in both cases read D49 before touching the
numbers.
"""
from __future__ import annotations

from bench.drift import (
    ARG_CAP,
    COMPLETE_ARGS,
    calls_of,
    load_agent_rows,
    path_of,
    repeats,
    summary,
    truncated_calls,
)


def test_the_study_still_holds_ten_agent_attempts_with_transcripts():
    rows = load_agent_rows()
    assert len(rows) == 10
    assert sum(len(calls_of(r)) for r in rows) == 521


def test_six_repeated_reads_survive_both_confounds():
    s = summary(load_agent_rows())
    assert s["repeats"] == 6
    assert s["by_tool"] == {"read_file": 6}
    assert s["attempts_affected"] == 4
    assert s["second_half"] == 4
    assert (s["gap_min"], s["gap_max"]) == (11, 38)


def test_read_file_arguments_are_never_truncated():
    """The load-bearing assumption of the whole measurement.

    `transcript_of` cuts every argument string at `ARG_CAP`. Two truncated
    records can agree and the calls still differ -- which is exactly what the
    `write_file` "repeats" turned out to be. The measurement is restricted to
    tools whose records are complete, so if `read_file` ever starts hitting the
    cap, this fails and the headline figure stops meaning what it says.
    """
    rows = load_agent_rows()
    cut = truncated_calls(rows)
    for tool in COMPLETE_ARGS:
        assert tool not in cut, f"{tool} arguments now hit the {ARG_CAP}-char cap"
    assert max(len(c["args"]) for r in rows for c in calls_of(r)
               if c["tool"] == "read_file") < ARG_CAP


def test_the_tools_excluded_for_truncation_are_the_expected_ones():
    assert truncated_calls(load_agent_rows()) == {
        "write_file": 40, "edit_file": 22, "run_command": 22, "propose_plan": 6, "finish": 5,
    }


def test_no_repeat_follows_an_identical_call_that_errored():
    """A retry after a failure is not drift, and none of these is a retry.

    Measured rather than assumed: if a future study does retry, this fails and
    the exclusion has to become a rule instead of an observation.
    """
    for row in load_agent_rows():
        items = row["transcript"]
        calls = calls_of(row)
        for found in repeats(row):
            first = found["position"] - found["gap"]
            between = items[items.index(calls[first]) : items.index(calls[found["position"]])]
            assert not any(i.get("kind") == "tool_result" and i.get("error") for i in between)


def test_a_write_file_repeat_is_not_counted_because_it_cannot_be_verified():
    """Guards the correction D49 records.

    `django__django-15814` writes the same path twice with argument records
    that agree -- and the results say 28 lines then 47 lines. Counting it was
    the mistake; this fails if the exclusion is ever dropped.
    """
    row = next(r for r in load_agent_rows() if r["instance_id"] == "django__django-15814")
    calls = calls_of(row)
    writes = [c for c in calls if c["tool"] == "write_file"]
    assert any(len(c["args"]) >= ARG_CAP for c in writes), "the record is truncated"
    assert all(f["tool"] == "read_file" for f in repeats(row))


def test_a_path_survives_a_truncated_argument_record():
    truncated = "{'path': 'a/b.py', 'content': '" + "x" * 400
    assert path_of(truncated[:ARG_CAP]) == "a/b.py"
    assert path_of("{'command': 'pytest -q'}") is None
    assert path_of("not a dict at all") is None


def test_a_repeat_is_not_counted_when_the_same_path_was_written_between():
    row = _row([
        _call("read_file", "{'path': 'a.py'}"),
        _call("write_file", "{'path': 'a.py', 'content': 'x'}"),
        _call("read_file", "{'path': 'a.py'}"),
    ])
    assert repeats(row) == []


def test_a_repeat_is_counted_when_a_different_path_was_written_between():
    row = _row([
        _call("read_file", "{'path': 'a.py'}"),
        _call("write_file", "{'path': 'other.py', 'content': 'x'}"),
        _call("read_file", "{'path': 'a.py'}"),
    ])
    found = repeats(row)
    assert [(f["tool"], f["gap"], f["path"]) for f in found] == [("read_file", 2, "a.py")]


def test_an_unparseable_argument_errs_towards_calling_the_repeat_legitimate():
    """No readable path means any edit excuses the repeat. Forgiving, by choice."""
    row = _row([
        _call("read_file", "{{ unparseable"),
        _call("edit_file", "{'path': 'unrelated.py', 'old': 'a', 'new': 'b'}"),
        _call("read_file", "{{ unparseable"),
    ])
    assert repeats(row) == []


def test_a_different_line_range_is_a_different_call():
    row = _row([
        _call("read_file", "{'path': 'a.py', 'start_line': 1, 'end_line': 50}"),
        _call("read_file", "{'path': 'a.py', 'start_line': 60, 'end_line': 90}"),
    ])
    assert repeats(row) == []


def test_only_tools_with_complete_records_are_counted():
    row = _row([
        _call("run_command", "{'command': 'pytest -q'}"),
        _call("run_command", "{'command': 'pytest -q'}"),
    ])
    assert repeats(row) == []
    assert len(repeats(row, tools=("run_command",))) == 1


# ------------------------------------------------------------------ helpers


def _call(tool: str, args: str) -> dict:
    return {"kind": "tool_call", "tool": tool, "args": args}


def _row(calls: list[dict]) -> dict:
    return {"instance_id": "synthetic", "transcript": calls}
