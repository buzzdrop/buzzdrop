"""The CLI sends an expiry only as an exact moment, in UTC (#250)."""
import argparse

import pytest

from conftest import (
    FIRST_MOMENT, LAST_MOMENT, MOMENTS_IN_RANGE, MOMENTS_OUT_OF_RANGE, import_buzz,
)
from timestamps import parse_expiry, to_utc_iso


buzz = import_buzz()


@pytest.mark.parametrize('raw, sent', [
    ('2026-12-31T23:59+01:00', '2026-12-31T22:59:00.000000+00:00'),
    ('2026-12-31T22:59Z', '2026-12-31T22:59:00.000000+00:00'),
    ('2026-12-31T22:59:30.5-05:00', '2027-01-01T03:59:30.500000+00:00'),
])
def test_an_expiry_with_a_zone_is_sent_in_utc(raw, sent):
    assert buzz.expiry_argument(raw) == sent


@pytest.mark.parametrize('raw', [
    '2028-02-29T12:00Z', '2028-03-01T00:30+01:00', '2026-10-08T14:00+14:00',
    '2026-10-08T23:59+23:59', '2026-10-08T21:00:00.000001Z', '2026-10-08T21:00:00z',
])
def test_the_cli_sends_what_the_server_would_have_stored(raw):
    assert buzz.expiry_argument(raw) == parse_expiry(raw)


@pytest.mark.parametrize('raw', ['2026-12-31T23:59', '2026-12-31'])
def test_an_expiry_without_a_zone_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='time zone'):
        buzz.expiry_argument(raw)


# Refused, but today's message blames a missing zone (#559): no match on it.
@pytest.mark.parametrize('raw', ['soon', '', ' ', 'Z',
                                 '2027-02-29T12:00Z', '2026-10-08T21:00+24:00', '10000-01-01T00:00Z'])
def test_an_expiry_that_is_not_a_moment_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError):
        buzz.expiry_argument(raw)


@pytest.mark.parametrize('raw, sent', list(zip(MOMENTS_IN_RANGE, [FIRST_MOMENT, LAST_MOMENT])))
def test_the_first_and_last_moments_utc_can_name_are_sent(raw, sent):
    assert buzz.expiry_argument(raw) == to_utc_iso(sent)


@pytest.mark.parametrize('raw', MOMENTS_OUT_OF_RANGE)
def test_a_moment_utc_cannot_name_is_refused_before_anything_is_sent(raw):
    with pytest.raises(argparse.ArgumentTypeError, match='out of range'):
        buzz.expiry_argument(raw)
