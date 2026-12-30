"""The CLI sends an expiry only as an exact moment, in UTC (#250), and
only one that has not yet come (#573)."""
import argparse
from datetime import datetime, timedelta, timezone

import pytest

from conftest import (
    LAST_MOMENT, MOMENTS_IN_RANGE, MOMENTS_OUT_OF_RANGE, TICK, import_buzz,
)
from timestamps import parse_expiry, to_utc_iso


buzz = import_buzz()

# Before every moment these tests send but the first UTC can name, so that
# what they check isn't whether the moment has come.
LONG_AGO = datetime(1, 1, 2, tzinfo=timezone.utc)


@pytest.mark.parametrize('raw, sent', [
    ('2026-12-31T23:59+01:00', '2026-12-31T22:59:00.000000+00:00'),
    ('2026-12-31T22:59Z', '2026-12-31T22:59:00.000000+00:00'),
    ('2026-12-31T22:59:30.5-05:00', '2027-01-01T03:59:30.500000+00:00'),
])
def test_an_expiry_with_a_zone_is_sent_in_utc(raw, sent):
    assert buzz.expiry_argument(raw, now=LONG_AGO) == sent


@pytest.mark.parametrize('raw', [
    '2028-02-29T12:00Z', '2028-03-01T00:30+01:00', '2026-10-08T14:00+14:00',
    '2026-10-08T23:59+23:59', '2026-10-08T21:00:00.000001Z', '2026-10-08T21:00:00z',
])
def test_the_cli_sends_what_the_server_would_have_stored(raw):
    assert buzz.expiry_argument(raw, now=LONG_AGO) == parse_expiry(raw)


@pytest.mark.parametrize('raw', ['2026-12-31T23:59', '2026-12-31', '2028-02-29T12:00'])
def test_an_expiry_without_a_zone_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='needs a time zone'):
        buzz.expiry_argument(raw)


@pytest.mark.parametrize('raw', ['2030-12-31Z', '2030-12-31z', '2030-12-31+01:00', '2030-12-31-05:00'])
def test_an_expiry_with_a_zone_but_no_time_of_day_is_refused_for_the_time(raw):
    # fromisoformat takes the zone for the time, so it looks zoneless (#559).
    with pytest.raises(argparse.ArgumentTypeError, match='needs a time of day'):
        buzz.expiry_argument(raw)


# The zone isn't what is wrong with these, so the message must not blame it (#559).
@pytest.mark.parametrize('raw', ['soon', '', ' ', 'Z', '2027-02-29T12:00', '2027-02-29T12:00Z',
                                 '2026-10-08T21:00+24:00', '10000-01-01T00:00Z'])
def test_an_expiry_that_is_not_a_moment_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='is not a valid time'):
        buzz.expiry_argument(raw)


def test_the_last_moment_utc_can_name_is_sent():
    assert buzz.expiry_argument(MOMENTS_IN_RANGE[-1]) == to_utc_iso(LAST_MOMENT)


@pytest.mark.parametrize('raw', [MOMENTS_IN_RANGE[0], '2000-01-01T00:00Z'])
def test_an_expiry_long_passed_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='already come'):
        buzz.expiry_argument(raw)


NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize('before', [timedelta(0), TICK])
def test_an_expiry_that_has_come_is_refused_before_anything_is_sent(before):
    # A drop that expires before it is sent is born dead; the server would
    # refuse it too, after a key share was spent.
    raw = (NOW - before).isoformat()
    with pytest.raises(argparse.ArgumentTypeError, match='already come'):
        buzz.expiry_argument(raw, now=NOW)


@pytest.mark.parametrize('zone', [timezone(timedelta(hours=14)), timezone(timedelta(hours=-12))])
def test_an_expiry_a_moment_ahead_is_sent_whatever_its_zone(zone):
    raw = (NOW + TICK).astimezone(zone).isoformat()
    assert buzz.expiry_argument(raw, now=NOW) == to_utc_iso(NOW + TICK)
    with pytest.raises(argparse.ArgumentTypeError, match='already come'):
        buzz.expiry_argument(NOW.astimezone(zone).isoformat(), now=NOW)


@pytest.mark.parametrize('raw', MOMENTS_OUT_OF_RANGE)
def test_a_moment_utc_cannot_name_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='out of range'):
        buzz.expiry_argument(raw)
