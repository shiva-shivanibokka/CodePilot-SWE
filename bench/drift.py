"""Repeated work in the agent's own transcripts, as a drift signal.

An agent drifting in a long session does the same thing twice: re-reads a file
it already read and that nothing has touched since. This counts that, from the
committed study transcripts only. It calls no model and spends nothing.

    python -m bench.drift

**Only `read_file` is counted, and that is the point of the exercise.** The
transcript stores each call's arguments as `str(arguments)[:300]`
(`transcript_of` in `codepilot/bench/harness.py`). For a tool whose arguments
are short the record is complete, and `read_file`'s never reach the cap in the
committed study. For `write_file` the file's whole content sits inside those
arguments, so every one of them is truncated, and two calls whose first 300
characters agree may have written entirely different files. They do, in this
data: the three `write_file` "repeats" an earlier version of this module
reported wrote 28 lines and then 47 lines to the same path, which the result
line one row below each call says plainly. `edit_file`, `propose_plan`,
`finish` and some `run_command` arguments are truncated too. Counting any of
them would be counting coincidences in a prefix.

**What is excluded, and why.** A repeat is counted only when no `write_file`
or `edit_file` touched the same path in between. A re-read after an edit may
be sensible; what it is not is forgetful. (It is not *required* either --
`Workspace.write` and `.edit` both refresh the read ledger with the new hash,
so a later edit needs no fresh read. The harness forces a re-read only when
something changes the file behind its back.) Retries are excluded by the data
rather than by a rule: of the byte-identical repeats in this study, none
followed an identical call that had errored.

**What is left.** Six repeated `read_file` calls out of 521 agent tool calls,
across four of the ten attempts, four of the six in the second half of their
attempt, with 11 to 38 calls between a read and its repeat. Each is the same
file and the same line range, with nothing having edited that path in between.

**What this is not.** Proof of drift. The transcript often does record why the
model acted -- its own commentary sits beside the calls -- and this module does
not read it. A repeat may have a reason; six is a floor on repeated work, not a
verdict, and it is far too small a number to support a claim about long-session
behaviour on its own.

**Known blind spot.** Only `write_file` and `edit_file` count as changing a
file. A shell command that edits or deletes one does not, and that is the case
where the harness genuinely does force a re-read. None of the six has a shell
command naming its file in between, so it does not affect this figure, but the
rule is weaker than it looks.

**What it cannot tell you.** Whether compaction caused any of it. Compaction
does emit events -- a `THINKING` note and a `COST` row with
`purpose="compaction"` -- but `transcript_of` keeps neither, and before D49 no
result row carried a count. From the cache-read totals the study's attempts ran
at roughly 10-18k tokens of context against a 100,000 default threshold, so
compaction almost certainly never ran here, and no correlation is available
from this data at all.
"""
from __future__ import annotations

import argparse
import ast
import collections
import json
import re
from pathlib import Path

STUDY = Path(__file__).resolve().parent / "results" / "haiku-study" / "main.jsonl"

#: Tools that change a file, so a later identical call has a new subject.
MUTATING = ("write_file", "edit_file")

#: Tools whose recorded arguments are complete rather than truncated, so two
#: identical records really are two identical calls. Checked, not assumed:
#: `tests/test_drift.py` fails if any of these ever hits the cap.
COMPLETE_ARGS = ("read_file",)

#: Length `transcript_of` truncates each argument string to.
ARG_CAP = 300

#: The argument repr puts `path` first, so it survives truncation even when the
#: rest of the dict does not.
_PATH_PREFIX = re.compile(r"^\{'path': '([^']*)'")


def load_agent_rows(path: Path = STUDY) -> list[dict]:
    """Agent-arm rows that carry a transcript, in file order."""
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("arm") == "agent" and isinstance(row.get("transcript"), list):
                rows.append(row)
    return rows


def path_of(args: str) -> str | None:
    """The `path` argument, if it can be read.

    Tries the prefix first because a truncated repr does not parse at all, and
    the path is the one field that always survives truncation. Falls back to
    parsing the whole repr for calls whose path is not first.

    Returning `None` makes `_changed_between` treat *any* edit as a change,
    which excuses the repeat -- so a path that cannot be read makes this
    measurement more forgiving, never harsher.
    """
    prefix = _PATH_PREFIX.match(args)
    if prefix:
        return prefix.group(1)
    try:
        parsed = ast.literal_eval(args)
    except (ValueError, SyntaxError):
        return None
    return parsed.get("path") if isinstance(parsed, dict) else None


def calls_of(row: dict) -> list[dict]:
    return [item for item in row["transcript"] if item.get("kind") == "tool_call"]


def truncated_calls(rows: list[dict]) -> dict[str, int]:
    """Calls per tool whose recorded arguments hit the cap, so are incomplete."""
    counts: collections.Counter[str] = collections.Counter()
    for row in rows:
        for call in calls_of(row):
            if len(call["args"]) >= ARG_CAP:
                counts[call["tool"]] += 1
    return dict(counts)


def repeats(row: dict, tools: tuple[str, ...] = COMPLETE_ARGS) -> list[dict]:
    """Repeated calls in one attempt whose subject had not changed since.

    Reported against the later call. Only `tools` are considered, because a
    truncated argument record cannot establish that two calls were the same.
    `position` and `total` index this attempt's tool calls, so a caller can ask
    whether repeats cluster late without re-deriving the order.
    """
    calls = calls_of(row)
    found: list[dict] = []
    seen: dict[str, int] = {}
    for index, call in enumerate(calls):
        key = json.dumps({"tool": call["tool"], "args": call["args"]}, sort_keys=True)
        first = seen.get(key)
        if (
            first is not None
            and call["tool"] in tools
            and not _changed_between(calls, first, index, path_of(call["args"]))
        ):
            found.append(
                {
                    "instance_id": row.get("instance_id"),
                    "tool": call["tool"],
                    "path": path_of(call["args"]),
                    "position": index,
                    "gap": index - first,
                    "total": len(calls),
                }
            )
        seen[key] = index
    return found


def _changed_between(calls: list[dict], first: int, second: int, path: str | None) -> bool:
    """Did anything edit this call's subject between the two calls?"""
    for call in calls[first + 1 : second]:
        if call["tool"] in MUTATING and (path is None or path_of(call["args"]) == path):
            return True
    return False


def summary(rows: list[dict]) -> dict:
    found = [r for row in rows for r in repeats(row)]
    gaps = sorted(r["gap"] for r in found)
    return {
        "attempts": len(rows),
        "calls": sum(len(calls_of(row)) for row in rows),
        "repeats": len(found),
        "by_tool": dict(collections.Counter(r["tool"] for r in found)),
        "second_half": sum(1 for r in found if r["position"] >= r["total"] / 2),
        "attempts_affected": len({r["instance_id"] for r in found}),
        "gap_min": gaps[0] if gaps else None,
        "gap_max": gaps[-1] if gaps else None,
        "found": found,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Repeated reads in the study transcripts.")
    ap.add_argument("--study", type=Path, default=STUDY,
                    help="results JSONL; the canary's rows live in a separate file")
    ap.add_argument("--per-call", action="store_true", help="list every repeat")
    args = ap.parse_args()

    rows = load_agent_rows(args.study)
    if not rows:
        print(f"no agent rows with a transcript in {args.study}")
        return 1
    s = summary(rows)

    print(f"repeated reads, {s['attempts']} agent attempts, {args.study}")
    print(f"  tool calls                 {s['calls']:5d}")
    pct = 100 * s["repeats"] / s["calls"] if s["calls"] else 0.0
    print(f"  repeated reads, unchanged  {s['repeats']:5d}  ({pct:.1f}% of calls)")
    print(f"  attempts affected          {s['attempts_affected']:5d} of {s['attempts']}")
    if s["repeats"]:
        print(f"  in the second half of the attempt: {s['second_half']} of {s['repeats']}")
        print(f"  calls between a read and its repeat: {s['gap_min']} to {s['gap_max']}")
    print()
    cut = truncated_calls(rows)
    print(f"  not assessable, arguments truncated at {ARG_CAP} characters:")
    print("    " + ", ".join(f"{t} {n}" for t, n in sorted(cut.items())))
    print("    Two such calls can agree in their record and differ in fact, so")
    print("    repeats of these tools are not counted. See the module docstring.")

    if args.per_call:
        print()
        for r in s["found"]:
            print(f"  {r['instance_id']:30s} {str(r['path'])[:42]:44s} "
                  f"call {r['position']:3d} of {r['total']:3d}, {r['gap']:3d} after the first")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
