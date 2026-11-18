import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from spooky.core.spooky_account import AccountStatus
from spooky.ui.companion_panel_window import _account_limit_messages


def account_status(**changes):
    values = {
        "email": "owner@example.com",
        "plan": "free",
        "questions_used_this_month": 5,
        "questions_per_month": 30,
        "questions_left_this_month": 25,
        "usage_resets_at": "2026-12-01T00:00:00.000Z",
        "question_credits_left_today": 0,
        "question_credits_per_day": 5,
        "task_credits_left": 0,
        "task_credits_per_month": 0,
        "task_credits_left_today": 0,
        "task_credits_per_day": 0,
    }
    values.update(changes)
    return AccountStatus(**values)


def test_free_daily_exhaustion_says_when_and_how_many_remain():
    assert _account_limit_messages(account_status()) == (
        "You've reached today's free question-credit limit. It resets at 00:00 UTC; 25 monthly credits remain.",
    )


def test_free_monthly_exhaustion_takes_precedence_over_daily_limit():
    status = account_status(questions_used_this_month=30, questions_left_this_month=0)
    assert _account_limit_messages(status) == ("You've used this month's free question credits. They reset December 1.",)


def test_pro_daily_and_task_limits_are_separately_explained():
    status = account_status(
        plan="pro",
        questions_per_month=150,
        questions_left_this_month=40,
        question_credits_per_day=20,
        task_credits_left=3,
        task_credits_per_month=5,
        task_credits_per_day=1,
    )
    assert _account_limit_messages(status) == (
        "You've reached today's Pro question-credit limit. It resets at 00:00 UTC.",
        "Today's task credit is used. Another is available at 00:00 UTC.",
    )


def test_pro_cycle_exhaustion_names_next_reset():
    status = account_status(
        plan="pro",
        questions_per_month=150,
        questions_left_this_month=0,
        renewal_at="2026-12-18T10:00:00.000Z",
    )
    assert _account_limit_messages(status) == ("You've used this cycle's question credits. They reset December 18.",)


def test_no_warning_when_question_and_task_allowances_remain():
    status = account_status(question_credits_left_today=2)
    assert _account_limit_messages(status) == ()
