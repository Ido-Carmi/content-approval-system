from datetime import date, datetime, time, timedelta

import pytest
import pytz

from scheduler import Scheduler

IL = pytz.timezone('Asia/Jerusalem')
NOON, EVENING = time(12, 0), time(18, 0)


@pytest.fixture
def sched(workdir):
    return Scheduler(database=None, facebook_handler=None)


def plain_week_thursday(sched):
    """A Thursday at least a week out whose Fri/Sun aren't holidays."""
    d = date.today() + timedelta(days=7)
    while True:
        if d.weekday() == 3 and not any(sched.is_jewish_holiday(d + timedelta(days=k)) for k in range(4)):
            return d
        d += timedelta(days=1)


def at(d, t):
    return IL.localize(datetime.combine(d, t))


def test_saturday_skipped_friday_morning_only(sched):
    thu = plain_week_thursday(sched)
    fri, sat, sun = thu + timedelta(1), thu + timedelta(2), thu + timedelta(3)
    windows = [NOON, EVENING]
    assert sched.windows_for_date(thu, windows) == windows
    assert sched.windows_for_date(fri, windows) == [NOON]
    assert sched.windows_for_date(sat, windows) == []
    assert sched.windows_for_date(sun, windows) == windows


def test_friday_rule_follows_skip_shabbat_setting(sched, workdir):
    from config import update_config
    update_config(skip_shabbat=False)
    thu = plain_week_thursday(sched)
    assert sched.windows_for_date(thu + timedelta(1), [NOON, EVENING]) == [NOON, EVENING]
    assert sched.windows_for_date(thu + timedelta(2), [NOON, EVENING]) == [NOON, EVENING]


def test_is_slot_allowed(sched):
    fri = plain_week_thursday(sched) + timedelta(1)
    assert sched.is_slot_allowed(at(fri, time(12, 30)))
    assert not sched.is_slot_allowed(at(fri, time(14, 0)))
    assert not sched.is_slot_allowed(at(fri + timedelta(1), NOON))


def test_holidays_match_previous_hardcoded_list_and_extend_past_2027(sched):
    for d in ['2026-04-02', '2026-09-21', '2027-04-22', '2027-10-23', '2028-04-11', '2030-04-18']:
        assert sched.is_jewish_holiday(date.fromisoformat(d)), d
    assert not sched.is_jewish_holiday(date(2026, 4, 22))   # Independence Day stays a posting day
    assert sched.should_skip_date(date(2028, 4, 11))


def test_append_slot_moves_from_thursday_to_friday_noon_then_sunday(sched):
    thu = plain_week_thursday(sched)
    taken = [at(thu, NOON).isoformat(), at(thu, EVENING).isoformat()]
    slot = sched.get_next_available_slot_local(taken, windows=[NOON, EVENING], append=True)
    assert slot == at(thu + timedelta(1), NOON)

    taken.append(slot.isoformat())
    slot = sched.get_next_available_slot_local(taken, windows=[NOON, EVENING], append=True)
    assert slot == at(thu + timedelta(3), NOON)


def test_append_never_backfills_earlier_gap(sched):
    thu = plain_week_thursday(sched)
    sun = thu + timedelta(3)
    taken = [at(sun, NOON).isoformat()]   # Thursday is empty, but the queue ends Sunday noon
    slot = sched.get_next_available_slot_local(taken, windows=[NOON, EVENING], append=True)
    assert slot == at(sun, EVENING)


def test_mixed_iso_formats_count_as_occupied(sched):
    thu = plain_week_thursday(sched)
    taken = [at(thu, NOON).isoformat(), at(thu, EVENING).astimezone(pytz.utc).isoformat()]
    slot = sched.get_next_available_slot_local(taken, windows=[NOON, EVENING], append=True)
    assert slot == at(thu + timedelta(1), NOON)
