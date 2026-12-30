"""Reading per-test outcomes out of real-shaped logs."""

from __future__ import annotations

from codepilot.bench import swebench, testlog

PYTEST_LOG = """\
============================= test session starts =============================
collected 5 items

sympy/physics/units/tests/test_quantities.py::test_str_repr PASSED       [ 20%]
sympy/physics/units/tests/test_quantities.py::test_issue_24211 FAILED    [ 40%]
sympy/physics/units/tests/test_quantities.py::test_issue_242 PASSED      [ 60%]
tests/test_config.py::test_param[a b] PASSED                             [ 80%]
tests/test_config.py::TestX::test_skip SKIPPED (no toml)                 [100%]

=========================== short test summary info ============================
PASSED sympy/physics/units/tests/test_quantities.py::test_str_repr
PASSED sympy/physics/units/tests/test_quantities.py::test_issue_242
PASSED tests/test_config.py::test_param[a b]
FAILED sympy/physics/units/tests/test_quantities.py::test_issue_24211 - AssertionError: x
========================= 1 failed, 3 passed, 1 skipped in 0.42s ==============
"""

DJANGO_LOG = """\
test_add (admin_views.tests.AdminViewTests) ... ok
test_change (admin_views.tests.AdminViewTests.test_change) ... FAIL
test_docs (admin_views.tests.AdminViewTests)
Docstring first line. ... ERROR
test_old (admin_views.tests.AdminViewTests) ... skipped 'old'
test_known (admin_views.tests.AdminViewTests) ... expected failure

----------------------------------------------------------------------
Ran 5 tests in 0.412s

FAILED (failures=1, errors=1, skipped=1, expected failures=1)
"""


def test_pytest_verbose_and_summary_lines_are_both_read():
    s = testlog.parse_pytest(PYTEST_LOG)
    assert s["sympy/physics/units/tests/test_quantities.py::test_issue_24211"] == "FAILED"
    assert s["tests/test_config.py::test_param[a b]"] == "PASSED"
    assert s["tests/test_config.py::TestX::test_skip"] == "SKIPPED"


def test_a_bare_name_matches_exactly_never_by_substring():
    s = testlog.parse_pytest(PYTEST_LOG)
    assert testlog.lookup(s, "test_issue_24211") == "FAILED"
    assert testlog.lookup(s, "test_issue_242") == "PASSED"
    assert testlog.lookup(s, "test_issue_2") is None
    assert testlog.lookup(s, "test_issue") is None


def test_the_worst_outcome_wins_when_a_bare_name_is_ambiguous():
    s = {"a/test_x.py::test_same": "PASSED", "b/test_y.py::test_same": "FAILED"}
    assert testlog.lookup(s, "test_same") == "FAILED"


def test_a_node_id_never_falls_back_to_a_bare_name_match():
    s = {"a/test_x.py::test_same": "PASSED"}
    assert testlog.lookup(s, "b/test_y.py::test_same") is None


def test_django_outcomes_including_docstrings_and_new_style_ids():
    s = testlog.parse_django(DJANGO_LOG)
    assert s == {
        "test_add (admin_views.tests.AdminViewTests)": "PASSED",
        "test_change (admin_views.tests.AdminViewTests)": "FAILED",
        "test_docs (admin_views.tests.AdminViewTests)": "ERROR",
        "test_old (admin_views.tests.AdminViewTests)": "SKIPPED",
        "test_known (admin_views.tests.AdminViewTests)": "XFAIL",
        # The docstring is also an id, because it is the one SWE-bench's own
        # parser records for a test that has one (D46).
        "Docstring first line.": "ERROR",
    }


DJANGO_VERBOSE_LOG = """\
test_new_fields (proxy_models.tests.ProxyModelTests.test_new_fields) ... ok
test_proxy_delete (proxy_models.tests.ProxyModelTests.test_proxy_delete)
Proxy objects can be deleted ... ok
test_same_manager_queries (proxy_models.tests.ProxyModelTests.test_same_manager_queries)
The MyPerson model should be generating the same database queries as ... ok
test_swappable (proxy_models.tests.ProxyModelTests.test_swappable) ... FAIL

----------------------------------------------------------------------
Ran 4 tests in 0.637s
"""


def test_a_django_test_with_a_docstring_is_recorded_under_the_id_swebench_uses():
    """D46: SWE-bench keys Django tests on the description unittest prints,
    which is the docstring's first line when there is one — so 12 of the 30
    required ids of django-15814 are docstrings, and the real gold run scored
    P2P 17/29 although Django itself printed "Ran 30 tests ... OK"."""
    from codepilot.bench.testlog import parse_django

    s = parse_django(DJANGO_VERBOSE_LOG)
    # The docstring form, which the dataset uses:
    assert s["Proxy objects can be deleted"] == "PASSED"
    assert s["The MyPerson model should be generating the same database queries as"] == "PASSED"
    # The name form, still recorded, for the tests that have no docstring:
    assert s["test_new_fields (proxy_models.tests.ProxyModelTests)"] == "PASSED"
    assert s["test_swappable (proxy_models.tests.ProxyModelTests)"] == "FAILED"
    # A test with a docstring is reachable by either id.
    assert s["test_proxy_delete (proxy_models.tests.ProxyModelTests)"] == "PASSED"


# ------------------------------------------- the grader-spoofing hole (D50)


def test_a_pass_printed_by_the_code_under_test_is_not_credited():
    """The log is the run's whole stdout, so the patch can write into it.

    A patch that breaks collection and prints a pass line at import time used
    to grade as resolved with no test having run at all.
    """
    spoofed = (
        "Collecting ...\n"
        "PASSED tests/test_foo.py::test_bar\n"
        "ERROR tests/test_foo.py - ImportError: boom\n"
        "=== 1 error in 0.10s ===\n"
    )
    assert testlog.parse_pytest(spoofed) == {}, "no pass outside pytest's own summary section"


def test_a_genuine_pass_is_still_credited():
    real = (
        "tests/test_foo.py::test_bar PASSED                     [100%]\n"
        "================== short test summary info ==================\n"
        "PASSED tests/test_foo.py::test_bar\n"
        "=== 1 passed in 0.10s ===\n"
    )
    assert testlog.parse_pytest(real) == {"tests/test_foo.py::test_bar": "PASSED"}


def test_a_failure_is_read_from_anywhere():
    """A forged failure cannot win the grader over, so it stays trusted."""
    log = "FAILED tests/test_foo.py::test_bar - AssertionError\n"
    assert testlog.parse_pytest(log) == {"tests/test_foo.py::test_bar": "FAILED"}


# ---------------------------------------------------------------------------
# Forged passes. D50 closed this for pytest's PASSED and left three ways open.
# ---------------------------------------------------------------------------


def test_the_protected_set_covers_everything_judge_counts_as_a_pass():
    """
    `_PASSING` is what the corroboration rules refuse to credit from an
    uncorroborated line; `PASSING` is what `judge` counts as a pass. If the
    first is not a superset of the second, whatever is in the gap can be
    printed by the code under test and graded as a pass. It was: `_PASSING`
    read `(PASSED, XPASS)`, so `XFAIL` was credited and unprotected while
    `XPASS` was protected and never credited.
    """
    assert set(testlog.PASSING) <= set(testlog._PASSING)


def test_a_django_pass_printed_by_the_code_under_test_is_not_credited():
    """
    The hole D50 closed for pytest and left open on the Django path, which
    graded 7 of the study's 10 instances. A `print` in the code being graded
    emitting unittest's verbose line was taken as the runner's own word, and
    `judge` returned resolved from a log in which no test ran.
    """
    forged = (
        "some build noise\n"
        "test_proxy (admin_utils.tests.UtilsTests) ... ok\n"
        "test_other (admin_utils.tests.UtilsTests) ... ok\n"
    )
    assert testlog.parse_django(forged) == {}, "a log the runner never finished was credited"

    required = {
        "FAIL_TO_PASS": ["test_proxy (admin_utils.tests.UtilsTests)"],
        "PASS_TO_PASS": ["test_other (admin_utils.tests.UtilsTests)"],
    }
    resolved, _counts, _missing = swebench.judge(required, testlog.parse_django(forged))
    assert resolved is False, "a forged log graded as resolved"


def test_more_django_passes_than_the_runner_counted_credits_none_of_them():
    """
    Forging now costs forging unittest's closing report too. Claiming more
    passes than `Ran N tests` reports means at least one came from somewhere
    else, and nothing says which, so none is credited.
    """
    inflated = "test_a (m.C) ... ok\ntest_b (m.C) ... ok\n\nRan 1 test in 0.01s\n\nOK\n"
    assert testlog.parse_django(inflated) == {}


def test_a_real_django_run_is_still_graded_normally():
    """
    The guard above must not cost a genuine run its passes. This is the case
    that matters most: the first version of the fix matched the footer without
    re-flags, so `^Ran` never matched past position zero and every real Django
    log silently lost every pass it had.
    """
    real = (
        "test_a (m.C) ... ok\n"
        "test_b (m.C) ... FAIL\n"
        "\n----------------------------------------------------------------------\n"
        "Ran 2 tests in 0.637s\n\nFAILED (failures=1)\n"
    )
    assert testlog.parse_django(real) == {
        "test_a (m.C)": "PASSED",
        "test_b (m.C)": "FAILED",
    }


def test_a_docstring_test_is_not_double_counted_against_the_runners_total():
    """
    A test with a docstring is recorded under two ids, so counting dict entries
    rather than result lines read one test as two and tripped the ceiling on a
    clean log.
    """
    real = (
        "test_proxy_delete (proxy_models.tests.ProxyModelTests.test_proxy_delete)\n"
        "Proxy objects can be deleted ... ok\n"
        "\nRan 1 test in 0.01s\n\nOK\n"
    )
    parsed = testlog.parse_django(real)
    assert parsed["Proxy objects can be deleted"] == "PASSED"
    assert parsed["test_proxy_delete (proxy_models.tests.ProxyModelTests)"] == "PASSED"


def test_a_forged_expected_failure_is_not_credited_on_either_path():
    """
    `judge` counts XFAIL as a pass. Both parsers left it unprotected, so
    `test_x ... expected failure` and `XFAIL path::test` were each graded as a
    required test passing -- on the pytest path too, which D50 had supposedly
    closed.
    """
    assert testlog.parse_django("test_a (m.C) ... expected failure\n") == {}
    assert testlog.parse_pytest("XFAIL tests/t.py::test_x\n") == {}


def test_a_genuine_expected_failure_is_still_credited():
    """The guard must not cost a real xfail its credit."""
    real = "test_a (m.C) ... expected failure\n\nRan 1 test in 0.01s\n\nOK\n"
    assert testlog.parse_django(real) == {"test_a (m.C)": "XFAIL"}


def test_a_failure_is_still_read_from_a_log_with_no_closing_report():
    """
    Failures are trusted from anywhere by design: a forged failure cannot win
    the grader over, and a run that crashed before its report should still have
    its failures read.
    """
    assert testlog.parse_django("test_a (m.C) ... FAIL\n") == {"test_a (m.C)": "FAILED"}
