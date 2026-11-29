"""Local UDP discovery, state, and command handling."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import (
    COMMAND_PORT,
    DEVICE_TIMEOUT_SECONDS,
    DOMAIN,
    MAX_DATAGRAM_SIZE,
    MAX_DEVICES,
    STATE_PORT,
    STATE_REFRESH_SECONDS,
    UPDATE_INTERVAL_SECONDS,
)
from .identity import stable_device_key
from .models import ModelProfile, resolve_model_profile
from .protocol import (
    FanState,
    encode_command,
    is_valid_source_address,
    parse_datagram,
)

LOGGER = logging.getLogger(__name__)
METRICS_STORAGE_VERSION = 1


@dataclass
class FanDevice:
    """Current in-memory state for a device heard on the local network."""

    device_id: str
    device_key: str
    host: str
    series: str | None
    profile: ModelProfile
    last_seen: float
    last_read_at: float | None = None
    power: bool | None = None
    speed: int | None = None
    sleep: bool | None = None
    timer: int | None = None
    led: bool | None = None
    brightness: int | None = None
    light_mode: str | None = None
    firmware: str | None = None
    available: bool = True


@dataclass(frozen=True)
class FanMetrics:
    """Last valid cumulative metrics reported by one fan."""

    runtime_seconds: int | None
    energy_joules: int | None
    last_reported: str | None


class _FanDatagramProtocol(asyncio.DatagramProtocol):
    """Forward UDP datagrams to the device manager."""

    def __init__(self, manager: "FanManager") -> None:
        self.manager = manager

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.manager.transport = cast(asyncio.DatagramTransport, transport)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.manager.handle_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        LOGGER.warning(
            "Atomberg UDP transport reported %s", type(exc).__name__
        )


class FanManager:
    """Owns the UDP listener and live device state for one config entry."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.transport: asyncio.DatagramTransport | None = None
        self.devices: dict[str, FanDevice] = {}
        self.metric_snapshots: dict[str, FanMetrics] = {}
        self._metrics_store = Store(
            hass, METRICS_STORAGE_VERSION, f"{DOMAIN}_metrics"
        )
        self._listeners: list[Callable[[FanDevice], None]] = []
        self._expiry_unsub: Callable[[], None] | None = None
        self._stopped = False

    async def async_start(self) -> None:
        """Bind the documented local state port and start availability checks."""
        await self._async_load_metric_snapshots()
        loop = asyncio.get_running_loop()
        await loop.create_datagram_endpoint(
            lambda: _FanDatagramProtocol(self),
            local_addr=("0.0.0.0", STATE_PORT),
            allow_broadcast=True,
            reuse_port=False,
        )
        LOGGER.info("Atomberg UDP listener is ready (port=%d)", STATE_PORT)
        self._expiry_unsub = async_track_time_interval(
            self.hass,
            self._expire_stale_devices,
            timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        LOGGER.debug(
            "Atomberg availability monitoring started "
            "(interval=%ds, device_timeout=%ds)",
            UPDATE_INTERVAL_SECONDS,
            DEVICE_TIMEOUT_SECONDS,
        )

    async def async_stop(self) -> None:
        """Release listener resources."""
        if self._stopped:
            return
        self._stopped = True
        LOGGER.info("Stopping Atomberg UDP listener")
        if self._expiry_unsub:
            self._expiry_unsub()
            self._expiry_unsub = None
        if self.transport:
            self.transport.close()
            self.transport = None
            LOGGER.info("Atomberg UDP listener close requested")
        if self.metric_snapshots:
            await self._metrics_store.async_save(self._serialize_metric_snapshots())
        self._listeners.clear()

    def async_add_listener(self, callback: Callable[[FanDevice], None]) -> None:
        """Subscribe to discovery and state changes."""
        self._listeners.append(callback)
        for device in self.devices.values():
            callback(device)

    def handle_datagram(self, payload: bytes, addr: tuple[str, int]) -> None:
        """Validate and apply a fan state datagram."""
        if not is_valid_source_address(addr[0]):
            return

        parsed = parse_datagram(payload)
        if parsed is None:
            LOGGER.debug(
                "Received an unrecognised Atomberg UDP datagram (size=%d bytes)",
                len(payload),
            )
            return

        key = stable_device_key(parsed.device_id)
        packet_type = "full_state" if parsed.has_state else "presence"
        now = time.monotonic()
        device = self.devices.get(key)
        is_new = device is None
        if device is None:
            if len(self.devices) >= MAX_DEVICES:
                self._remove_stale_devices(now)
                if len(self.devices) >= MAX_DEVICES:
                    LOGGER.warning("Ignoring Atomberg device discovery limit")
                    return
            profile = resolve_model_profile(parsed.series)
            device = FanDevice(
                device_id=parsed.device_id,
                device_key=key,
                host=addr[0],
                series=parsed.series,
                profile=profile,
                last_seen=now,
            )
            self.devices[key] = device
            LOGGER.info(
                "Discovered Atomberg fan "
                "(device_hash=%s, packet_type=%s, reported_series=%s)",
                key[:8].upper(),
                packet_type,
                parsed.series or "unknown",
            )
        else:
            device.host = addr[0]
            device.last_seen = now
            device.available = True
            if parsed.series and parsed.series != device.series:
                device.series = parsed.series
                device.profile = resolve_model_profile(parsed.series)

        self._apply_state(device, parsed)
        self._update_metric_snapshot(key, parsed)
        if parsed.series and parsed.series != device.series:
            device.series = parsed.series
            device.profile = resolve_model_profile(parsed.series)
        for callback in tuple(self._listeners):
            callback(device)
        if is_new and not parsed.has_state:
            self._request_state_refresh(device, now)

    def _update_metric_snapshot(self, device_key: str, state: FanState) -> None:
        """Retain valid counters and schedule a debounced persistent snapshot."""
        if state.runtime_seconds is None and state.energy_joules is None:
            return
        previous = self.metric_snapshots.get(device_key)
        self.metric_snapshots[device_key] = FanMetrics(
            runtime_seconds=(
                state.runtime_seconds
                if state.runtime_seconds is not None
                else previous.runtime_seconds if previous else None
            ),
            energy_joules=(
                state.energy_joules
                if state.energy_joules is not None
                else previous.energy_joules if previous else None
            ),
            last_reported=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        self._metrics_store.async_delay_save(
            self._serialize_metric_snapshots, delay=5
        )

    def _serialize_metric_snapshots(self) -> dict[str, dict[str, int | str | None]]:
        """Return JSON-compatible metrics keyed only by hashed device identity."""
        return {
            device_key: {
                "runtime_seconds": metrics.runtime_seconds,
                "energy_joules": metrics.energy_joules,
                "last_reported": metrics.last_reported,
            }
            for device_key, metrics in self.metric_snapshots.items()
        }

    async def _async_load_metric_snapshots(self) -> None:
        """Restore last known counters so totals survive restarts and outages."""
        stored = await self._metrics_store.async_load()
        if stored is None:
            return
        if not isinstance(stored, dict):
            LOGGER.warning("Ignoring malformed stored Atomberg metric snapshots")
            return

        for device_key, record in stored.items():
            if (
                not isinstance(device_key, str)
                or not re.fullmatch(r"[0-9a-f]{64}", device_key)
                or not isinstance(record, dict)
            ):
                LOGGER.warning("Ignoring malformed stored Atomberg metric snapshot")
                continue
            runtime_seconds = self._stored_counter(record.get("runtime_seconds"))
            energy_joules = self._stored_counter(record.get("energy_joules"))
            if runtime_seconds is None and energy_joules is None:
                LOGGER.warning("Ignoring stored Atomberg snapshot without counters")
                continue
            last_reported = record.get("last_reported")
            self.metric_snapshots[device_key] = FanMetrics(
                runtime_seconds=runtime_seconds,
                energy_joules=energy_joules,
                last_reported=(
                    last_reported if isinstance(last_reported, str) else None
                ),
            )

    @staticmethod
    def _stored_counter(value: Any) -> int | None:
        """Accept only non-negative integer counters from local storage."""
        if type(value) is int and 0 <= value <= 2**63 - 1:
            return value
        return None

    @staticmethod
    def _apply_state(device: FanDevice, state: FanState) -> None:
        """Apply only fields explicitly present and valid in the datagram."""
        if not state.has_state:
            return
        for state_field, device_field in (
            ("power", "power"),
            ("speed", "speed"),
            ("sleep", "sleep"),
            ("timer_hours", "timer"),
            ("led", "led"),
            ("brightness", "brightness"),
            ("light_mode", "light_mode"),
        ):
            value = getattr(state, state_field)
            if value is not None:
                setattr(device, device_field, value)

    def _request_state_refresh(self, device: FanDevice, now: float) -> None:
        """Ask an announced fan for state without sending repeated read packets."""
        if (
            not device.available
            or self.transport is None
            or (
                device.last_read_at is not None
                and now - device.last_read_at < STATE_REFRESH_SECONDS
            )
        ):
            return
        try:
            self.send_command(device, read=1)
        except RuntimeError as err:
            LOGGER.warning("Unable to request Atomberg fan state: %s", err)
            return
        device.last_read_at = now

    def _expire_stale_devices(self, _now: Any) -> None:
        """Mark devices offline after state broadcasts stop."""
        current_time = time.monotonic()
        self._remove_stale_devices(current_time)
        for device in tuple(self.devices.values()):
            self._request_state_refresh(device, current_time)

    def _remove_stale_devices(self, current_time: float) -> None:
        """Free slots for devices that have exceeded the availability timeout."""
        for key, device in tuple(self.devices.items()):
            if current_time - device.last_seen <= DEVICE_TIMEOUT_SECONDS:
                continue
            if device.available:
                LOGGER.info(
                    "Atomberg fan timed out; marking unavailable "
                    "(device_hash=%s, timeout_threshold=%ds)",
                    key[:8].upper(),
                    DEVICE_TIMEOUT_SECONDS,
                )
                device.available = False
                for callback in tuple(self._listeners):
                    callback(device)
            self.devices.pop(key, None)

    def send_command(self, device: FanDevice, **fields: bool | int | str) -> None:
        """Send a validated command to a device heard on the local network."""
        self._send_command_payload(device, encode_command(**fields))

    def send_commands(
        self, device: FanDevice, payloads: tuple[bytes, ...]
    ) -> None:
        """Send a group of already validated, separate protocol commands."""
        for payload in payloads:
            self._send_command_payload(device, payload)

    def _send_command_payload(self, device: FanDevice, payload: bytes) -> None:
        """Send one encoded command to a previously discovered fan."""
        if not device.available or not device.host:
            raise RuntimeError("The Atomberg fan is not available on the local network")
        if self.transport is None:
            raise RuntimeError("The Atomberg local UDP listener is not running")
        if not payload or len(payload) > MAX_DATAGRAM_SIZE:
            raise ValueError("Invalid Atomberg command payload")
        self.transport.sendto(payload, (device.host, COMMAND_PORT))
        LOGGER.debug("Sent a local command to Atomberg device %s", device.device_key[:12])
