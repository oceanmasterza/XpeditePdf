"""Application update accounting for sustained Reader motion."""

from benchmarks.flow import motion_summary


def test_partial_and_empty_scroll_updates_do_not_hide_jank():
    rows = [
        dict(old=0, bar=1, end=19, completed=20, coverage="full"),
        dict(old=1, bar=2, end=39, completed=40, coverage="partial"),
        dict(old=2, bar=3, end=59, completed=60, coverage="empty"),
        dict(old=3, bar=4, end=79, completed=80, coverage="full"),
        dict(old=4, bar=5, end=99, completed=100, coverage="full"),
    ]
    assert motion_summary(rows, 0) == dict(
        duration_ms=100,
        moved=5,
        updates=5,
        full=3,
        partial=1,
        empty=1,
        full_updates_per_second=30,
        full_gap_ms=[40, 60, 60],
    )


def test_coalesced_input_and_unpainted_tail_count_toward_elapsed_time():
    rows = [
        dict(old=1, bar=2, end=30),
        dict(old=2, bar=3, end=50, completed=51, coverage="full"),
        dict(old=3, bar=4, end=110),
    ]
    summary = motion_summary(rows, 10)
    assert summary["full_updates_per_second"] == 10
    assert summary["moved"] == 3 and summary["updates"] == 1
    assert summary["full_gap_ms"] is None


def test_stationary_input_without_updates_has_zero_rate():
    result = motion_summary([dict(old=0, bar=0, end=30)], 10)
    assert result["moved"] == result["updates"] == result["full_updates_per_second"] == 0
    assert result["full_gap_ms"] is None
