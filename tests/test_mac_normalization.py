"""Tests for MAC-address normalisation (config_flow._normalize_mac).

Pure unit tests — ``config_flow`` imports fine under the conftest stubs, so
unlike the flow's behavioural tests these run on every platform rather than
Linux CI only. That matters here: MAC parsing is the integration's most
user-facing input validation, and getting it wrong locks people out of setup.
"""

from __future__ import annotations

import pytest

from custom_components.fanimation.config_flow import _normalize_mac

CANONICAL = "00:00:5E:00:53:A0"


class TestConsistentSeparators:
    """The forms HA's own format_mac() already understood."""

    @pytest.mark.parametrize(
        "raw",
        [
            "00:00:5E:00:53:A0",  # colons
            "00-00-5E-00-53-A0",  # dashes
            "0000.5E00.53A0",  # dotted (Cisco style)
            "00005E0053A0",  # bare hex
            "00:00:5e:00:53:a0",  # lowercase
            "  00:00:5E:00:53:A0  ",  # surrounding whitespace
        ],
    )
    def test_accepted_and_canonicalised(self, raw: str) -> None:
        assert _normalize_mac(raw) == CANONICAL


class TestMixedSeparators:
    """Regression: partially separated input used to be rejected outright.

    ``format_mac`` only recognises fully consistent forms and silently returns
    anything else unchanged, so these fell through to the invalid_mac error even
    though the address is unambiguous.
    """

    @pytest.mark.parametrize(
        "raw",
        [
            "00:00:5E:0053:A0",  # a colon dropped mid-address
            "00:005E0053A0",  # only the first separator typed
            "00005E0053:A0",  # only the last separator typed
            "00-00:5E-00:53-A0",  # dashes and colons mixed
            "00 00 5E 00 53 A0",  # spaces
            "00:00-5E.00 53A0",  # every separator at once
        ],
    )
    def test_accepted_and_canonicalised(self, raw: str) -> None:
        assert _normalize_mac(raw) == CANONICAL


class TestRejected:
    """Stripping separators must not turn genuinely bad input into a valid MAC."""

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "not-a-mac",
            "not-a-mac-address",
            "00:00:5E:00:53",  # 10 hex digits — too short
            "00:00:5E:00:53:A0:FF",  # 14 hex digits — too long
            "00:00:5E:00:53:AG",  # G is not hex
            "00:00:5E:00:53:A",  # 11 hex digits
            "CeilingFan",
        ],
    )
    def test_returns_none(self, raw: str) -> None:
        assert _normalize_mac(raw) is None


def test_output_is_stable_under_reapplication() -> None:
    """Canonical output must itself normalise to the same value.

    The reconfigure flow compares the result against the stored unique_id, so a
    non-idempotent normaliser would make an unchanged MAC look like a change.
    """
    once = _normalize_mac("00:00:5E:0053:A0")
    assert once is not None
    assert _normalize_mac(once) == once
