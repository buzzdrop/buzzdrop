"""Timestamps are UTC instants, whatever zone the host runs in (#250)."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from conftest import FIRST_MOMENT, LAST_MOMENT, MOMENTS_IN_RANGE, MOMENTS_OUT_OF_RANGE, TICK
from timestamps import (
    ExpiryOutOfRange,
    ExpiryPassed,
    now_iso,
    parse_expiry,
    parse_upcoming_expiry,
    parse_timestamp,
    to_utc_iso,
    utcnow,
)


def test_the_suite_runs_on_a_host_that_is_not_on_warsaw_time():
    # conftest pins TZ, so a naive datetime.now() can't pass for UTC or
    # for Warsaw time without a test noticing.
    offset = datetime.now().astimezone().utcoffset()
    assert offset not in (timedelta(0), timedelta(hours=1), timedelta(hours=2))


def test_utcnow_is_the_current_instant_in_utc():
    before = time.time()
    now = utcnow()
    assert now.tzinfo is timezone.utc
    # datetime keeps microseconds, time.time() more: allow for the rounding.
    assert before - 0.001 <= now.timestamp() <= time.time() + 0.001


def test_stored_timestamps_carry_the_utc_offset_at_a_fixed_width():
    stamp = now_iso()
    assert stamp.endswith('+00:00')
    # Microseconds always present, so stored values sort as text.
    assert len(stamp) == len('2026-01-01T00:00:00.000000+00:00')


def test_to_utc_iso_converts_an_aware_time_and_refuses_a_naive_one():
    warsaw_evening = datetime(2026, 10, 8, 21, 0, tzinfo=timezone(timedelta(hours=2)))
    assert to_utc_iso(warsaw_evening) == '2026-10-08T19:00:00.000000+00:00'
    with pytest.raises(ValueError):
        to_utc_iso(datetime(2026, 10, 8, 21, 0))


def test_text_order_of_stored_values_is_time_order():
    early = datetime(2026, 10, 8, 19, 0, tzinfo=timezone.utc)
    late = early + timedelta(microseconds=1)
    assert to_utc_iso(early) < to_utc_iso(late)


def test_parse_timestamp_reads_a_stored_value_as_an_aware_instant():
    assert parse_timestamp('2026-10-08T19:00:00+00:00') == datetime(
        2026, 10, 8, 19, 0, tzinfo=timezone.utc)
    # Every stored value is UTC; one still missing its offset is read as UTC
    # too, never as the host's zone.
    assert parse_timestamp('2026-10-08T19:00:00') == datetime(
        2026, 10, 8, 19, 0, tzinfo=timezone.utc)
    assert parse_timestamp(None) is None
    assert parse_timestamp('') is None
    with pytest.raises(ValueError):
        parse_timestamp('not a time')


def test_parse_expiry_takes_an_exact_moment_and_stores_it_in_utc():
    assert parse_expiry('2026-10-08T21:00+02:00') == '2026-10-08T19:00:00.000000+00:00'
    assert parse_expiry('2026-10-08T19:00:00.000Z') == '2026-10-08T19:00:00.000000+00:00'


@pytest.mark.parametrize('raw, stored', [
    # 29 February exists in UTC although the uploader's calendar is elsewhere.
    ('2028-02-29T12:00Z', '2028-02-29T12:00:00.000000+00:00'),
    ('2028-03-01T00:30+01:00', '2028-02-29T23:30:00.000000+00:00'),
    ('2027-03-01T00:30+01:00', '2027-02-28T23:30:00.000000+00:00'),
    # The widest offsets in use, and the widest a time can carry.
    ('2026-10-08T14:00+14:00', '2026-10-08T00:00:00.000000+00:00'),
    ('2026-10-07T12:00-12:00', '2026-10-08T00:00:00.000000+00:00'),
    ('2026-10-08T23:59+23:59', '2026-10-08T00:00:00.000000+00:00'),
    ('2026-10-08T21:00:00.000001Z', '2026-10-08T21:00:00.000001+00:00'),
])
def test_parse_expiry_at_the_edges_of_the_calendar_and_the_zones(raw, stored):
    assert parse_expiry(raw) == stored


@pytest.mark.parametrize('raw', [
    '2027-02-29T12:00Z', '2100-02-29T12:00Z', '2026-13-01T00:00Z', '2026-04-31T00:00Z',
    '2026-10-08T21:60Z', '2026-10-08T21:00+24:00', '0000-01-01T00:00Z', '10000-01-01T00:00Z',
    'Z', '🕛Z',
])
def test_parse_expiry_refuses_a_moment_that_does_not_exist(raw):
    with pytest.raises(ValueError):
        parse_expiry(raw)


@pytest.mark.parametrize('raw', ['2026-10-08T21:00', '2026-10-08', 'tomorrow', ''])
def test_parse_expiry_refuses_a_time_without_an_offset(raw):
    # A wall-clock time without a zone can't be pinned to an instant.
    with pytest.raises(ValueError):
        parse_expiry(raw)


@pytest.mark.parametrize('raw, stored', list(zip(MOMENTS_IN_RANGE, [FIRST_MOMENT, LAST_MOMENT])))
def test_parse_expiry_takes_the_first_and_last_moments_utc_can_name(raw, stored):
    assert parse_expiry(raw) == to_utc_iso(stored)


@pytest.mark.parametrize('raw', MOMENTS_OUT_OF_RANGE)
def test_parse_expiry_refuses_a_moment_utc_cannot_name(raw):
    with pytest.raises(ValueError):
        parse_expiry(raw)


def test_parse_expiry_reads_z_without_relying_on_python_3_11(monkeypatch):
    # A Passenger host may run a Python whose fromisoformat refuses 'Z'.
    import timestamps

    class OldDatetime(datetime):
        @classmethod
        def fromisoformat(cls, value):
            if value.endswith('Z'):
                raise ValueError('Invalid isoformat string')
            return datetime.fromisoformat(value)

    monkeypatch.setattr(timestamps, 'datetime', OldDatetime)
    assert timestamps.parse_expiry('2026-10-08T19:00:00.000Z') == '2026-10-08T19:00:00.000000+00:00'


def test_an_upcoming_expiry_a_moment_ahead_is_stored(clock):
    assert parse_upcoming_expiry(clock.iso(TICK)) == clock.iso(TICK)


@pytest.mark.parametrize('offset', [timedelta(0), -TICK])
def test_an_upcoming_expiry_refuses_now_and_the_moment_before(clock, offset):
    # A drop or dropzone that expires before it is sent is born dead (#573).
    with pytest.raises(ExpiryPassed):
        parse_upcoming_expiry(clock.iso(offset))


@pytest.mark.parametrize('zone', [timezone(timedelta(hours=14)), timezone(timedelta(hours=-12))])
def test_an_upcoming_expiry_compares_instants_not_wall_clocks(clock, zone):
    # Far ahead of UTC or far behind, the same instant is still now.
    with pytest.raises(ExpiryPassed):
        parse_upcoming_expiry(clock.now.astimezone(zone).isoformat())
    assert parse_upcoming_expiry((clock.now + TICK).astimezone(zone).isoformat()) == clock.iso(TICK)


def test_an_upcoming_expiry_takes_the_last_moment_utc_can_name():
    assert parse_upcoming_expiry(MOMENTS_IN_RANGE[-1]) == to_utc_iso(LAST_MOMENT)


def test_an_upcoming_expiry_refuses_the_first_moment_utc_can_name_as_passed():
    with pytest.raises(ExpiryPassed):
        parse_upcoming_expiry(MOMENTS_IN_RANGE[0])


@pytest.mark.parametrize('raw', MOMENTS_OUT_OF_RANGE)
def test_an_upcoming_expiry_out_of_range_is_out_of_range_not_passed(raw):
    with pytest.raises(ExpiryOutOfRange):
        parse_upcoming_expiry(raw)


@pytest.mark.parametrize('raw', ['2099-10-08T21:00', 'tomorrow', ''])
def test_an_upcoming_expiry_still_needs_an_exact_moment(raw):
    with pytest.raises(ValueError) as caught:
        parse_upcoming_expiry(raw)
    assert not isinstance(caught.value, ExpiryPassed)
