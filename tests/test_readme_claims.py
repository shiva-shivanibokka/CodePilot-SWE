"""The README's test count, pinned.

This number has drifted three times: once before (recorded in
`.claude/skills/re-derive-numbers/SKILL.md`) and twice in a single session, the
second time because fixing it to the right value was immediately invalidated by
the tests added in the same commit. The skill already said "nothing pins the
prose", which turned out to describe the problem without preventing it.

So it is pinned here. Collection is cheap next to the suite, and a wrong number
in the README is now a failing test rather than something a reviewer has to
notice.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"
CLAIM = re.compile(r"#\s*(\d+)\s+passed,\s*(\d+)\s+skipped")


def test_the_readme_states_a_test_count():
    assert CLAIM.search(README.read_text(encoding="utf-8")), (
        "the README's `pytest -q` line should say how many tests there are"
    )


def test_the_readme_test_count_matches_collection():
    """Compare the README's claim to what pytest actually collects.

    Collection, not a run: this must not recurse into executing the suite.
    """
    claimed = CLAIM.search(README.read_text(encoding="utf-8"))
    passed, skipped = int(claimed.group(1)), int(claimed.group(2))

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--collect-only", "-p", "no:cacheprovider"],
        cwd=README.parent,
        capture_output=True,
        text=True,
        timeout=600,
    )
    found = re.search(r"(\d+)\s+tests? collected", proc.stdout)
    assert found, f"could not read a collection count:\n{proc.stdout[-2000:]}"
    collected = int(found.group(1))

    assert collected == passed + skipped, (
        f"README says {passed} passed + {skipped} skipped = {passed + skipped}, "
        f"but pytest collects {collected}. Update the README's `pytest -q` line."
    )
