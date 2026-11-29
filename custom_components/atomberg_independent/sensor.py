"""Diagnostic and cumulative metric sensors for Atomberg fans."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CO2_KG_PER_KWH, DOMAIN
from .coordinator import FanDevice, FanManager, FanMetrics
from .entity import AtombergEntity

JOULES_PER_KILOWATT_HOUR = 3_600_000
SECONDS_PER_HOUR = 3_600


def _energy_kwh(metrics: FanMetrics | None) -> float | None:
    """Convert a stored energy counter to kilowatt-hours."""
    if metrics is None or metrics.energy_joules is None:
        return None
    return metrics.energy_joules / JOULES_PER_KILOWATT_HOUR


class AtombergConnectionSensor(AtombergEntity, SensorEntity):
    """Report the current local connection state."""

    _attr_translation_key = "connection"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["Wi-Fi", "Offline"]

    @property
    def native_value(self) -> str:
        """Return Wi-Fi when the device is heard, otherwise offline."""
        return "Wi-Fi" if self.device.available else "Offline"


class AtombergSeriesSensor(AtombergEntity, SensorEntity):
    """Report the fan's advertised series without guessing a retail model."""

    _attr_translation_key = "reported_series"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str:
        """Return the series code or unknown."""
        return self.device.series or "Unknown"


class _AtombergFanMetricSensor(AtombergEntity, SensorEntity):
    """Keep the last valid cumulative metric visible during fan outages."""

    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2
    metric_key: str

    @property
    def metrics(self) -> FanMetrics | None:
        """Return the fan's last persisted metric snapshot."""
        return self.manager.metric_snapshots.get(self.device.device_key)

    @property
    def available(self) -> bool:
        """Keep a previously reported total available while the fan is offline."""
        return self.native_value is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose freshness separately from the retained cumulative value."""
        metrics = self.metrics
        attributes: dict[str, Any] = {
            "stale": not self.device.available,
            "atomberg_scope": "fan",
            "atomberg_metric": self.metric_key,
        }
        if self.metric_key == "runtime" and metrics:
            attributes["runtime_seconds"] = metrics.runtime_seconds
        if metrics and metrics.last_reported:
            attributes["last_reported"] = metrics.last_reported
        return attributes


class AtombergRuntimeSensor(_AtombergFanMetricSensor):
    """Report cumulative fan runtime."""

    metric_key = "runtime"
    _attr_translation_key = "runtime"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = "h"

    @property
    def native_value(self) -> float | None:
        """Convert the reported runtime counter from seconds to hours."""
        metrics = self.metrics
        if metrics is None or metrics.runtime_seconds is None:
            return None
        return metrics.runtime_seconds / SECONDS_PER_HOUR


class AtombergEnergySensor(_AtombergFanMetricSensor):
    """Report cumulative fan energy."""

    metric_key = "energy"
    _attr_translation_key = "energy_used"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = "kWh"

    @property
    def native_value(self) -> float | None:
        """Convert the reported energy counter from joules to kilowatt-hours."""
        return _energy_kwh(self.metrics)


class AtombergCo2Sensor(_AtombergFanMetricSensor):
    """Estimate cumulative CO2 savings from the reported energy counter."""

    metric_key = "co2_saved"
    _attr_translation_key = "estimated_co2_saved"
    _attr_native_unit_of_measurement = "kg"

    @property
    def native_value(self) -> float | None:
        """Apply the app-calibrated estimate to cumulative energy in kWh."""
        energy = _energy_kwh(self.metrics)
        if energy is None:
            return None
        return energy * CO2_KG_PER_KWH


class _AtombergAggregateSensor(SensorEntity):
    """Aggregate the last known cumulative values across discovered fans."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    metric_key: str

    def __init__(self, manager: FanManager, metric_key: str) -> None:
        self.manager = manager
        self.metric_key = metric_key
        self._attr_unique_id = f"{DOMAIN}_total_{metric_key}"

    def _values(self) -> list[int]:
        """Return known per-fan counters for this aggregate."""
        values: list[int] = []
        for metrics in self.manager.metric_snapshots.values():
            value = (
                metrics.runtime_seconds
                if self.metric_key == "runtime"
                else metrics.energy_joules
            )
            if value is not None:
                values.append(value)
        return values

    @property
    def available(self) -> bool:
        """Become available when at least one fan has reported this metric."""
        return bool(self._values())

    @property
    def native_value(self) -> float | None:
        """Return the total in the entity's declared unit."""
        values = self._values()
        if not values:
            return None
        total = sum(values)
        if self.metric_key == "runtime":
            return total / SECONDS_PER_HOUR
        energy_kwh = total / JOULES_PER_KILOWATT_HOUR
        if self.metric_key == "co2_saved":
            return energy_kwh * CO2_KG_PER_KWH
        return energy_kwh

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show how many known fan totals are online versus retained offline."""
        known_keys = {
            key
            for key, metrics in self.manager.metric_snapshots.items()
            if (
                metrics.runtime_seconds is not None
                if self.metric_key == "runtime"
                else metrics.energy_joules is not None
            )
        }
        online_keys = {
            key for key, device in self.manager.devices.items() if device.available
        }
        online_fans = len(known_keys & online_keys)
        attributes: dict[str, Any] = {
            "atomberg_scope": "aggregate",
            "atomberg_metric": self.metric_key,
            "description": (
                "Sum of last-known values across fans; offline fans are included."
            ),
            "fans_with_data": len(known_keys),
            "online_fans": online_fans,
            "stale_fans": len(known_keys) - online_fans,
        }
        runtime_values = self._values() if self.metric_key == "runtime" else []
        if runtime_values:
            attributes["runtime_seconds"] = sum(runtime_values)
        return attributes


class AtombergTotalRuntimeSensor(_AtombergAggregateSensor):
    """Report summed runtime as fan-hours."""

    _attr_name = "Total fan runtime"
    _attr_translation_key = "total_runtime"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = "h"

    def __init__(self, manager: FanManager) -> None:
        super().__init__(manager, "runtime")


class AtombergTotalEnergySensor(_AtombergAggregateSensor):
    """Report cumulative energy used by all fans."""

    _attr_name = "Total fan energy used"
    _attr_translation_key = "total_energy_used"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = "kWh"

    def __init__(self, manager: FanManager) -> None:
        super().__init__(manager, "energy")


class AtombergTotalCo2Sensor(_AtombergAggregateSensor):
    """Report estimated CO2 savings across all fans."""

    _attr_name = "Total estimated CO2 saved"
    _attr_translation_key = "total_estimated_co2_saved"
    _attr_native_unit_of_measurement = "kg"

    def __init__(self, manager: FanManager) -> None:
        super().__init__(manager, "co2_saved")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[FanManager],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up per-fan sensors and integration-wide totals."""
    manager = entry.runtime_data
    entities: dict[str, list[AtombergEntity]] = {}
    aggregate_entities = [
        AtombergTotalRuntimeSensor(manager),
        AtombergTotalEnergySensor(manager),
        AtombergTotalCo2Sensor(manager),
    ]
    async_add_entities(aggregate_entities)
    initializing = True

    def remove_cached_entity(
        device_key: str, removed_entity: AtombergEntity
    ) -> None:
        """Forget a per-fan entity when Home Assistant removes it."""
        cached = entities.get(device_key)
        if cached is None or removed_entity not in cached:
            return
        cached.remove(removed_entity)
        if not cached:
            entities.pop(device_key)

    def device_updated(device: FanDevice) -> None:
        current = entities.get(device.device_key)
        if current is None:
            current = []
            entities[device.device_key] = current
        else:
            for entity in current:
                entity.device = device
                entity.async_write_ha_state()

        candidates: list[AtombergEntity] = [
            AtombergConnectionSensor(manager, device, "connection", "Connection"),
            AtombergSeriesSensor(manager, device, "series", "Reported series"),
        ]
        if device.series == "M1":
            candidates.extend(
                (
                    AtombergRuntimeSensor(manager, device, "runtime", "Runtime"),
                    AtombergEnergySensor(
                        manager, device, "energy_used", "Energy used"
                    ),
                    AtombergCo2Sensor(
                        manager, device, "estimated_co2_saved", "Estimated CO2 saved"
                    ),
                )
            )

        existing_ids = {entity.unique_id for entity in current}
        new_entities = [
            entity for entity in candidates if entity.unique_id not in existing_ids
        ]
        for entity in new_entities:
            entity.async_on_remove(
                lambda key=device.device_key, removed=entity: remove_cached_entity(
                    key, removed
                )
            )
        if new_entities:
            current.extend(new_entities)
            async_add_entities(new_entities)

        if not initializing:
            for entity in aggregate_entities:
                entity.async_write_ha_state()

    manager.async_add_listener(device_updated)
    initializing = False
