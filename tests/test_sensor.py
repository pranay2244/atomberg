"""Tests for per-fan metrics and integration-wide totals."""

import asyncio
import unittest
from types import SimpleNamespace

from ha_test_stubs import ensure_homeassistant_modules

ensure_homeassistant_modules()

from custom_components.atomberg_independent.coordinator import (
    FanDevice,
    FanManager,
    FanMetrics,
)
from custom_components.atomberg_independent.models import resolve_model_profile
from custom_components.atomberg_independent.sensor import (
    AtombergCo2Sensor,
    AtombergEnergySensor,
    AtombergRuntimeSensor,
    AtombergTotalCo2Sensor,
    AtombergTotalEnergySensor,
    AtombergTotalRuntimeSensor,
    async_setup_entry,
)


class FanMetricSensorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = FanManager(object())
        self.device = FanDevice(
            device_id="02:00:00:00:00:01",
            device_key="a" * 64,
            host="192.168.1.10",
            series="M1",
            profile=resolve_model_profile("M1"),
            last_seen=0,
            available=False,
        )
        self.manager.metric_snapshots[self.device.device_key] = FanMetrics(
            runtime_seconds=10_108_885,
            energy_joules=112_674_519,
            last_reported="2026-11-29T15:58:28+00:00",
        )

    def test_per_fan_metrics_convert_raw_counters_and_retain_offline_values(self) -> None:
        runtime = AtombergRuntimeSensor(
            self.manager, self.device, "runtime", "Runtime"
        )
        energy = AtombergEnergySensor(
            self.manager, self.device, "energy_used", "Energy used"
        )
        co2 = AtombergCo2Sensor(
            self.manager, self.device, "estimated_co2_saved", "Estimated CO2 saved"
        )

        self.assertAlmostEqual(runtime.native_value, 2_808.0236, places=3)
        self.assertAlmostEqual(energy.native_value, 31.2985, places=3)
        self.assertAlmostEqual(co2.native_value, 18.1531, places=3)
        self.assertTrue(runtime.available)
        self.assertTrue(energy.available)
        self.assertTrue(co2.available)
        self.assertTrue(energy.extra_state_attributes["stale"])
        self.assertEqual(
            runtime.extra_state_attributes["atomberg_metric"], "runtime"
        )
        self.assertEqual(
            runtime.extra_state_attributes["runtime_seconds"], 10_108_885
        )
        self.assertEqual(
            energy.extra_state_attributes["atomberg_scope"], "fan"
        )

    def test_aggregate_sensors_sum_known_fan_counters(self) -> None:
        self.manager.metric_snapshots["b" * 64] = FanMetrics(
            runtime_seconds=7_200,
            energy_joules=7_200_000,
            last_reported="2026-11-29T15:58:28+00:00",
        )

        runtime = AtombergTotalRuntimeSensor(self.manager)
        energy = AtombergTotalEnergySensor(self.manager)
        co2 = AtombergTotalCo2Sensor(self.manager)

        self.assertAlmostEqual(runtime.native_value, 2_810.0236, places=3)
        self.assertAlmostEqual(energy.native_value, 33.2985, places=3)
        self.assertAlmostEqual(co2.native_value, 19.3131, places=3)
        self.assertEqual(energy.extra_state_attributes["fans_with_data"], 2)
        self.assertEqual(energy.extra_state_attributes["stale_fans"], 2)
        self.assertEqual(
            runtime.extra_state_attributes["atomberg_scope"], "aggregate"
        )
        self.assertEqual(
            runtime.extra_state_attributes["runtime_seconds"], 10_116_085
        )
        self.assertEqual(runtime._attr_name, "Total fan runtime")
        self.assertIn(
            "last-known",
            runtime.extra_state_attributes["description"],
        )

    def test_aggregate_sensors_are_unavailable_without_metric_samples(self) -> None:
        manager = FanManager(object())
        runtime = AtombergTotalRuntimeSensor(manager)

        self.assertFalse(AtombergTotalEnergySensor(manager).available)
        self.assertIsNone(AtombergTotalEnergySensor(manager).native_value)
        self.assertNotIn("runtime_seconds", runtime.extra_state_attributes)

    def test_removed_per_fan_entity_is_recreated_on_next_update(self) -> None:
        self.manager.devices[self.device.device_key] = self.device
        added_entities = []

        asyncio.run(
            async_setup_entry(
                None,
                SimpleNamespace(runtime_data=self.manager),
                added_entities.extend,
            )
        )
        connection = next(
            entity
            for entity in added_entities
            if getattr(entity, "_attr_translation_key", None) == "connection"
        )
        connection._on_remove[0]()
        added_entities.clear()

        self.manager._listeners[0](self.device)

        self.assertEqual(len(added_entities), 1)
        self.assertEqual(
            getattr(added_entities[0], "_attr_translation_key", None),
            "connection",
        )


if __name__ == "__main__":
    unittest.main()
