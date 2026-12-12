"""Tests for the Fanimation coordinator tiered availability logic.

These are pure unit tests that mock the device layer and test the
coordinator's failure counting, state preservation, and notification
logic. They run on all platforms (no HA test harness required).
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.fanimation.const import (
    CONF_NOTIFY_ON_DISCONNECT,
    CONF_UNAVAILABLE_THRESHOLD,
    DEFAULT_NOTIFY_ON_DISCONNECT,
    DEFAULT_UNAVAILABLE_THRESHOLD,
    POLL_FAST,
    POLL_FAST_CYCLES,
    POLL_SLOW,
)
from custom_components.fanimation.device import FanimationState


def _make_coordinator(
    unavailable_threshold: int = DEFAULT_UNAVAILABLE_THRESHOLD,
    notify_on_disconnect: bool = DEFAULT_NOTIFY_ON_DISCONNECT,
):
    """Create a coordinator with mocked HA and device for unit testing.

    Returns (coordinator, mock_device, mock_hass).
    """
    from custom_components.fanimation.coordinator import FanimationCoordinator

    mock_hass = MagicMock()
    mock_hass.services = MagicMock()
    mock_hass.services.async_call = AsyncMock()

    mock_device = MagicMock()
    mock_device.mac = "AA:BB:CC:DD:EE:FF"
    mock_device.name = "Test Fan"
    mock_device.async_get_status = AsyncMock()
    mock_device.disconnect = AsyncMock()

    mock_entry = MagicMock()
    mock_entry.options = {
        CONF_UNAVAILABLE_THRESHOLD: unavailable_threshold,
        CONF_NOTIFY_ON_DISCONNECT: notify_on_disconnect,
    }

    coordinator = FanimationCoordinator(mock_hass, mock_device, mock_entry)
    return coordinator, mock_device, mock_hass


class TestTieredAvailability:
    """Tests for the tiered availability logic."""

    @pytest.mark.asyncio
    async def test_success_resets_failures(self) -> None:
        coordinator, mock_device, _ = _make_coordinator()
        mock_device.async_get_status.return_value = FanimationState(speed=1)

        result = await coordinator._async_update_data()

        assert result.speed == 1
        assert coordinator.connection_failures == 0

    @pytest.mark.asyncio
    async def test_first_failure_timestamp_marks_streak_start(self) -> None:
        """``first_failure_at`` pins the START of a failure streak and clears on
        recovery — it feeds the real-elapsed-downtime connection_status."""
        coordinator, mock_device, _ = _make_coordinator()
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        await coordinator._async_update_data()
        started = coordinator.first_failure_at
        assert started is not None

        await coordinator._async_update_data()  # second failure: streak start unchanged
        assert coordinator.first_failure_at == started

        mock_device.async_get_status.side_effect = None
        mock_device.async_get_status.return_value = FanimationState(speed=1)
        await coordinator._async_update_data()
        assert coordinator.first_failure_at is None

    @pytest.mark.asyncio
    async def test_failure_below_threshold_returns_last_state(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=12)
        coordinator.data = FanimationState(speed=2, downlight=50)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        result = await coordinator._async_update_data()

        assert result.speed == 2
        assert result.downlight == 50
        assert coordinator.connection_failures == 1

    @pytest.mark.asyncio
    async def test_failure_at_threshold_raises_update_failed(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailed

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=3)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        for _i in range(2):
            result = await coordinator._async_update_data()
            assert result is not None

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()

        assert coordinator.connection_failures == 3

    @pytest.mark.asyncio
    async def test_threshold_zero_never_raises(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=0)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        for _ in range(100):
            result = await coordinator._async_update_data()
            assert result is not None

        assert coordinator.connection_failures == 100

    @pytest.mark.asyncio
    async def test_no_prior_state_always_raises(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailed

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=0)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()

    @pytest.mark.asyncio
    async def test_success_after_failures_resets_counter(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=12)
        coordinator.data = FanimationState(speed=1)

        mock_device.async_get_status.side_effect = Exception("BLE timeout")
        for _ in range(5):
            await coordinator._async_update_data()
        assert coordinator.connection_failures == 5

        mock_device.async_get_status.side_effect = None
        mock_device.async_get_status.return_value = FanimationState(speed=3)
        result = await coordinator._async_update_data()

        assert result.speed == 3
        assert coordinator.connection_failures == 0

    @pytest.mark.asyncio
    async def test_none_response_below_threshold_returns_last_state(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=12)
        coordinator.data = FanimationState(speed=2)
        mock_device.async_get_status.return_value = None

        result = await coordinator._async_update_data()

        assert result.speed == 2
        assert coordinator.connection_failures == 1

    @pytest.mark.asyncio
    async def test_none_response_at_threshold_raises(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailed

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=2)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.return_value = None

        await coordinator._async_update_data()  # failure 1

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()  # failure 2 = threshold


class TestPersistentNotification:
    """Tests for the persistent notification logic."""

    @pytest.mark.asyncio
    async def test_notification_fires_on_first_failure(self) -> None:
        coordinator, mock_device, mock_hass = _make_coordinator(notify_on_disconnect=True)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        await coordinator._async_update_data()

        mock_hass.services.async_call.assert_called_once()
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][0] == "persistent_notification"
        assert call_args[0][1] == "create"

    @pytest.mark.asyncio
    async def test_notification_does_not_refire_on_subsequent_failures(self) -> None:
        coordinator, mock_device, mock_hass = _make_coordinator(notify_on_disconnect=True)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        await coordinator._async_update_data()
        await coordinator._async_update_data()

        create_calls = [c for c in mock_hass.services.async_call.call_args_list if c[0][1] == "create"]
        assert len(create_calls) == 1

    @pytest.mark.asyncio
    async def test_notification_dismissed_on_recovery(self) -> None:
        coordinator, mock_device, mock_hass = _make_coordinator(notify_on_disconnect=True)
        coordinator.data = FanimationState(speed=1)

        mock_device.async_get_status.side_effect = Exception("BLE timeout")
        await coordinator._async_update_data()

        mock_device.async_get_status.side_effect = None
        mock_device.async_get_status.return_value = FanimationState(speed=1)
        await coordinator._async_update_data()

        dismiss_calls = [c for c in mock_hass.services.async_call.call_args_list if c[0][1] == "dismiss"]
        assert len(dismiss_calls) == 1

    @pytest.mark.asyncio
    async def test_notification_disabled_does_not_fire(self) -> None:
        coordinator, mock_device, mock_hass = _make_coordinator(notify_on_disconnect=False)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        await coordinator._async_update_data()

        mock_hass.services.async_call.assert_not_called()


class TestLogWhenUnavailable:
    """Silver `log-when-unavailable`: warn once on loss, log once on recovery.

    The old code warned on every failed poll, so a fan that was unreachable for
    a day produced ~288 identical warnings. These tests pin the once-each
    behaviour and the hand-off to HA's own logging on hard escalation.
    """

    @pytest.mark.asyncio
    async def test_warns_once_across_many_soft_failures(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=0)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        with patch("custom_components.fanimation.coordinator.LOGGER") as logger:
            for _ in range(5):
                await coordinator._async_update_data()

        # One warning despite five failed polls; the rest drop to debug.
        assert logger.warning.call_count == 1
        assert coordinator._unavailable_logged is True

    @pytest.mark.asyncio
    async def test_logs_recovery_once(self) -> None:
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=0)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")
        for _ in range(3):
            await coordinator._async_update_data()

        mock_device.async_get_status.side_effect = None
        mock_device.async_get_status.return_value = FanimationState(speed=2)
        with patch("custom_components.fanimation.coordinator.LOGGER") as logger:
            await coordinator._async_update_data()

        logger.info.assert_called_once()
        assert coordinator._unavailable_logged is False

    @pytest.mark.asyncio
    async def test_hard_escalation_hands_off_logging(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailed

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=2)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        await coordinator._async_update_data()  # soft failure 1 → warned
        assert coordinator._unavailable_logged is True

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()  # failure 2 = threshold → hard

        # Flag reset so HA's coordinator owns subsequent loss/recovery logging.
        assert coordinator._unavailable_logged is False


class TestUnreachableException:
    """Hard failures raise UpdateFailedUnreachable where HA has it (2026.12+).

    HA's coordinator logs plain UpdateFailed at error level on every outage;
    the subclass makes it log the first failure once at info level, which is
    what `log-when-unavailable` asks for. hacs.json still allows HA 2025.8,
    so older HA must get plain UpdateFailed rather than an ImportError.
    """

    @pytest.mark.asyncio
    async def test_reaching_the_threshold_raises_update_failed_unreachable(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=1)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        with pytest.raises(UpdateFailedUnreachable):
            await coordinator._async_update_data()

    @pytest.mark.asyncio
    async def test_failing_with_no_prior_state_raises_update_failed_unreachable(self) -> None:
        from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable

        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=0)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        with pytest.raises(UpdateFailedUnreachable):
            await coordinator._async_update_data()

    @pytest.mark.asyncio
    async def test_home_assistant_before_2026_12_gets_plain_update_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from homeassistant.helpers import update_coordinator
        from homeassistant.helpers.update_coordinator import UpdateFailed

        monkeypatch.delattr(update_coordinator, "UpdateFailedUnreachable")
        coordinator, mock_device, _ = _make_coordinator(unavailable_threshold=1)
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        with pytest.raises(UpdateFailed) as excinfo:
            await coordinator._async_update_data()
        assert type(excinfo.value) is UpdateFailed


class TestFastPoll:
    """Cover the fast/slow poll transition and async_start_fast_poll."""

    @pytest.mark.asyncio
    async def test_start_fast_poll_sets_interval_and_refreshes(self) -> None:
        coordinator, _, _ = _make_coordinator()
        # Stub HA's refresh scheduler — we only assert our own bookkeeping.
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_start_fast_poll()

        assert coordinator._fast_poll_remaining == POLL_FAST_CYCLES
        assert coordinator.update_interval == timedelta(seconds=POLL_FAST)
        coordinator.async_request_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fast_poll_decrements_and_reverts_to_slow(self) -> None:
        coordinator, mock_device, _ = _make_coordinator()
        mock_device.async_get_status.return_value = FanimationState(speed=1)
        coordinator._fast_poll_remaining = 1
        coordinator.update_interval = timedelta(seconds=POLL_FAST)

        await coordinator._async_update_data()

        assert coordinator._fast_poll_remaining == 0
        assert coordinator.update_interval == timedelta(seconds=POLL_SLOW)

    @pytest.mark.asyncio
    async def test_fast_poll_stays_fast_until_cycles_exhausted(self) -> None:
        coordinator, mock_device, _ = _make_coordinator()
        mock_device.async_get_status.return_value = FanimationState(speed=1)
        coordinator._fast_poll_remaining = 2
        coordinator.update_interval = timedelta(seconds=POLL_FAST)

        await coordinator._async_update_data()

        assert coordinator._fast_poll_remaining == 1
        assert coordinator.update_interval == timedelta(seconds=POLL_FAST)


class TestGetOptionFallback:
    """The coordinator reads options through the shared helper (options.py)."""

    @pytest.mark.asyncio
    async def test_failure_handling_uses_defaults_without_options(self) -> None:
        """With an empty options dict, failure handling falls back to defaults
        (notification on, threshold 12) — exercising get_option's fallback
        branch through the real call path."""
        coordinator, mock_device, mock_hass = _make_coordinator()
        coordinator.config_entry.options = {}  # falsy → fall through to defaults
        coordinator.data = FanimationState(speed=1)
        mock_device.async_get_status.side_effect = Exception("BLE timeout")

        result = await coordinator._async_update_data()

        assert result.speed == 1  # soft-unavailable: stale state returned
        mock_hass.services.async_call.assert_awaited()  # default notify=True fired


class TestNotificationEdgeCases:
    """Cover the notification early-returns and error-swallowing paths."""

    @pytest.mark.asyncio
    async def test_create_noop_when_already_active(self) -> None:
        coordinator, _, mock_hass = _make_coordinator()
        coordinator._notification_active = True
        await coordinator._async_create_notification()
        mock_hass.services.async_call.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_swallows_service_error(self) -> None:
        coordinator, _, mock_hass = _make_coordinator()
        mock_hass.services.async_call.side_effect = Exception("HA service down")
        # Must not raise even though the persistent-notification call fails.
        await coordinator._async_create_notification()
        assert coordinator._notification_active is True

    @pytest.mark.asyncio
    async def test_dismiss_noop_when_not_active(self) -> None:
        coordinator, _, mock_hass = _make_coordinator()
        assert coordinator._notification_active is False
        await coordinator._async_dismiss_notification()
        mock_hass.services.async_call.assert_not_called()

    @pytest.mark.asyncio
    async def test_dismiss_swallows_service_error(self) -> None:
        coordinator, _, mock_hass = _make_coordinator()
        coordinator._notification_active = True
        mock_hass.services.async_call.side_effect = Exception("HA service down")
        await coordinator._async_dismiss_notification()
        assert coordinator._notification_active is False
