"""DataUpdateCoordinator for Fanimation BLE fans."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_NOTIFY_ON_DISCONNECT,
    CONF_UNAVAILABLE_THRESHOLD,
    DEFAULT_NOTIFY_ON_DISCONNECT,
    DEFAULT_UNAVAILABLE_THRESHOLD,
    DOMAIN,
    LOGGER,
    POLL_FAST,
    POLL_FAST_CYCLES,
    POLL_SLOW,
)
from .device import FanimationDevice, FanimationState
from .options import get_option


def _unreachable(message: str) -> UpdateFailed:
    """Build the exception for a fan that cannot be reached.

    HA 2026.12 added UpdateFailedUnreachable, which the coordinator logs once
    at info level instead of at error level on every outage, as the
    log-when-unavailable rule asks. hacs.json still allows HA 2025.8, so look
    it up when needed and fall back to plain UpdateFailed on older releases.
    Import it directly once the hacs.json minimum reaches 2026.12.
    """
    exc_type: type[UpdateFailed] = getattr(update_coordinator, "UpdateFailedUnreachable", UpdateFailed)
    return exc_type(message)


class FanimationCoordinator(DataUpdateCoordinator[FanimationState]):
    """Coordinator that polls the fan via BLE and manages fast/slow poll cycles."""

    def __init__(self, hass: HomeAssistant, device: FanimationDevice, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN}_{device.mac}",
            update_interval=timedelta(seconds=POLL_SLOW),
            config_entry=entry,
        )
        self.device = device
        self._fast_poll_remaining = 0
        self._connection_failures = 0
        # Streak start for real elapsed-downtime reporting: failure count alone
        # can't tell 3 slow polls (15 min) from a 3-cycle fast-poll burst (~3 s).
        self._first_failure_at: datetime | None = None
        self._notification_active = False
        # Gate the "unreachable" warning so it logs once on loss, not every poll.
        self._unavailable_logged = False

    @property
    def connection_failures(self) -> int:
        """Return the number of consecutive connection failures."""
        return self._connection_failures

    @property
    def first_failure_at(self) -> datetime | None:
        """Return when the current failure streak started (None when healthy)."""
        return self._first_failure_at

    async def _async_update_data(self) -> FanimationState:
        """Poll the fan for current state with tiered availability.

        The BLE connection is kept alive between polls so that user
        commands (light toggle, speed change) respond instantly instead
        of waiting 10-20 s for a fresh BLE connection.  If the fan
        drops the connection on its own, ``_on_disconnect`` sets the
        client to ``None`` and the next poll/command reconnects
        transparently.  Disconnect only happens on error (to force a
        clean reconnect) or when the config entry is unloaded.

        Tiered availability:
        - On failure, return last-known state (if available) instead of
          immediately raising UpdateFailed.
        - After ``unavailable_threshold`` consecutive failures, raise
          UpdateFailed so HA marks entities unavailable.
        - If threshold is 0, never raise (always return last-known state).
        - If no prior state exists, always raise (can't show stale data
          that doesn't exist).
        """
        try:
            state = await self.device.async_get_status()
        except Exception as err:
            # Disconnect on failure to force clean reconnect next time
            await self.device.disconnect()
            return await self._async_handle_failure(f"Connection to {self.device.name} failed: {err}")

        if state is None:
            return await self._async_handle_failure(f"No response from {self.device.name}")

        # --- Success ---
        failures = self._connection_failures
        self._connection_failures = 0
        self._first_failure_at = None

        # Recovery housekeeping. Log restoration once, but only if we logged the
        # loss ourselves (soft-unavailable path). Once we've escalated to
        # UpdateFailed, HA's coordinator owns the "recovered" message.
        if failures > 0:
            await self._async_dismiss_notification()
            if self._unavailable_logged:
                LOGGER.info(
                    "%s is reachable again after %d failed poll(s)",
                    self.device.name,
                    failures,
                )
                self._unavailable_logged = False

        # Manage fast/slow polling transition
        if self._fast_poll_remaining > 0:
            self._fast_poll_remaining -= 1
            if self._fast_poll_remaining == 0:
                self.update_interval = timedelta(seconds=POLL_SLOW)
                LOGGER.debug("Reverting to slow poll for %s", self.device.name)

        return state

    async def _async_handle_failure(self, error_msg: str) -> FanimationState:
        """Handle a poll failure with tiered availability logic.

        Increments the failure counter, optionally fires a persistent
        notification on the first failure, and decides whether to return
        last-known state (soft unavailable) or raise UpdateFailed (hard
        unavailable) based on the configured threshold.
        """
        self._connection_failures += 1
        if self._connection_failures == 1:
            self._first_failure_at = dt_util.utcnow()

        # --- Persistent notification (fires once on first failure) ---
        notify = get_option(self.config_entry, CONF_NOTIFY_ON_DISCONNECT, DEFAULT_NOTIFY_ON_DISCONNECT)
        if notify and self._connection_failures == 1:
            await self._async_create_notification()

        # --- Availability decision ---
        threshold = get_option(self.config_entry, CONF_UNAVAILABLE_THRESHOLD, DEFAULT_UNAVAILABLE_THRESHOLD)

        if threshold > 0 and self._connection_failures >= threshold:
            # Hard unavailable — dismiss notification (HA shows unavailable natively).
            # Hand logging off to HA's coordinator, which logs the failure once
            # (at info level on HA 2026.12+, see _unreachable) and the recovery
            # once via last_update_success.
            await self._async_dismiss_notification()
            self._unavailable_logged = False
            raise _unreachable(f"{error_msg} after {self._connection_failures} attempts")

        if self.data is not None:
            # Soft unavailable — return stale data, entities stay available.
            # Warn once on the transition, then drop to debug so a fan that is
            # unreachable for hours doesn't fill the log with one line per poll.
            if not self._unavailable_logged:
                LOGGER.warning("%s — returning last known state; will keep retrying", error_msg)
                self._unavailable_logged = True
            else:
                LOGGER.debug(
                    "%s (%d failures) — still returning last known state",
                    error_msg,
                    self._connection_failures,
                )
            return self.data

        # No prior state at all — must raise regardless of threshold
        raise _unreachable(f"{error_msg} and no prior state available")

    async def async_start_fast_poll(self) -> None:
        """Switch to fast polling after a command."""
        self._fast_poll_remaining = POLL_FAST_CYCLES
        self.update_interval = timedelta(seconds=POLL_FAST)
        LOGGER.debug(
            "Fast polling for %s (%d cycles)",
            self.device.name,
            POLL_FAST_CYCLES,
        )
        await self.async_request_refresh()

    def _notification_id(self) -> str:
        """Return a deterministic notification ID for this fan."""
        return f"fanimation_{self.device.mac.replace(':', '_')}_unreachable"

    async def _async_create_notification(self) -> None:
        """Fire a persistent notification that the fan is unreachable."""
        if self._notification_active:
            return
        self._notification_active = True
        try:
            await self.hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "notification_id": self._notification_id(),
                    "title": f"Fanimation: {self.device.name} unreachable",
                    "message": (
                        f"{self.device.name} has not responded to Bluetooth polls. "
                        f"The integration will keep trying. Entities show last known state."
                    ),
                },
            )
        except Exception:  # noqa: S110
            pass  # Don't let notification failure break polling

    async def _async_dismiss_notification(self) -> None:
        """Dismiss the unreachable notification."""
        if not self._notification_active:
            return
        self._notification_active = False
        try:
            await self.hass.services.async_call(
                "persistent_notification",
                "dismiss",
                {"notification_id": self._notification_id()},
            )
        except Exception:  # noqa: S110
            pass
