"""Tests for Home Assistant config-entry setup behavior."""

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ha_test_stubs import ensure_homeassistant_modules

ensure_homeassistant_modules()

from custom_components.atomberg_independent import (
    METRICS_CARD_PATH,
    async_setup,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.atomberg_independent.const import INTEGRATION_VERSION, NAME


class FakeManager:
    def __init__(self) -> None:
        self.stop_calls = 0

    async def async_start(self) -> None:
        pass

    async def async_stop(self) -> None:
        self.stop_calls += 1


class ConfigEntryTitleTests(unittest.TestCase):
    def test_metrics_card_is_registered_as_frontend_module(self) -> None:
        registered_paths = []

        class FakeHttp:
            async def async_register_static_paths(self, paths) -> None:
                registered_paths.extend(paths)

        hass = SimpleNamespace(http=FakeHttp(), data={})

        result = asyncio.run(async_setup(hass, {}))

        self.assertTrue(result)
        self.assertEqual(len(registered_paths), 1)
        self.assertEqual(registered_paths[0].url_path, METRICS_CARD_PATH)
        self.assertTrue(Path(registered_paths[0].path).is_file())
        self.assertEqual(
            hass.data["extra_js_urls"],
            [f"{METRICS_CARD_PATH}?v={INTEGRATION_VERSION}"],
        )

    def test_existing_entry_title_is_updated_to_current_name(self) -> None:
        entry = SimpleNamespace(title="Atomberg Independent", runtime_data=None)

        class FakeConfigEntries:
            reloaded_entry_id = None

            def async_update_entry(self, updated_entry, *, title: str) -> None:
                updated_entry.title = title

            async def async_forward_entry_setups(self, *_args) -> None:
                pass

            async def async_reload(self, entry_id: str) -> None:
                self.reloaded_entry_id = entry_id

        class FakeBus:
            def __init__(self) -> None:
                self.event_type = None
                self.callback = None

            def async_listen_once(self, event_type, callback):
                self.event_type = event_type
                self.callback = callback
                return lambda: None

        hass = SimpleNamespace(
            config_entries=FakeConfigEntries(),
            bus=FakeBus(),
        )
        entry.unload_callbacks = []
        entry.async_on_unload = entry.unload_callbacks.append
        entry.entry_id = "atomberg-entry"
        reload_listeners = []
        entry.add_update_listener = lambda callback: (
            reload_listeners.append(callback) or (lambda: None)
        )
        manager = FakeManager()

        with patch(
            "custom_components.atomberg_independent.coordinator.FanManager",
            return_value=manager,
        ), self.assertLogs(
            "custom_components.atomberg_independent", level="INFO"
        ) as logs:
            result = asyncio.run(async_setup_entry(hass, entry))

        self.assertTrue(result)
        self.assertEqual(entry.title, NAME)
        self.assertIs(entry.runtime_data, manager)
        self.assertEqual(hass.bus.event_type, "homeassistant_stop")
        self.assertEqual(len(entry.unload_callbacks), 2)
        self.assertEqual(len(reload_listeners), 1)
        asyncio.run(reload_listeners[0](hass, entry))
        self.assertEqual(hass.config_entries.reloaded_entry_id, entry.entry_id)
        self.assertTrue(
            any(
                "Setting up Atomberg integration" in message
                for message in logs.output
            )
        )
        self.assertTrue(
            any("setup completed" in message for message in logs.output)
        )
        with self.assertLogs(
            "custom_components.atomberg_independent", level="INFO"
        ) as shutdown_logs:
            asyncio.run(hass.bus.callback(None))
        self.assertIn(
            "Home Assistant shutdown detected; stopping Atomberg",
            shutdown_logs.output[0],
        )
        self.assertEqual(manager.stop_calls, 1)

    def test_unload_logs_failure_without_stopping_listener(self) -> None:
        class FakeConfigEntries:
            async def async_unload_platforms(self, *_args) -> bool:
                return False

        hass = SimpleNamespace(config_entries=FakeConfigEntries())
        entry = SimpleNamespace(runtime_data=FakeManager())

        with self.assertLogs(
            "custom_components.atomberg_independent", level="WARNING"
        ) as logs:
            result = asyncio.run(async_unload_entry(hass, entry))

        self.assertFalse(result)
        self.assertIn("listener remains active", logs.output[-1])

    def test_unload_stops_manager_after_platforms_unload(self) -> None:
        manager = FakeManager()
        manager.stopped = False

        async def stop_manager() -> None:
            manager.stopped = True

        manager.async_stop = stop_manager

        class FakeConfigEntries:
            async def async_unload_platforms(self, *_args) -> bool:
                return True

        hass = SimpleNamespace(config_entries=FakeConfigEntries())
        entry = SimpleNamespace(runtime_data=manager)

        with self.assertLogs(
            "custom_components.atomberg_independent", level="INFO"
        ) as logs:
            result = asyncio.run(async_unload_entry(hass, entry))

        self.assertTrue(result)
        self.assertTrue(manager.stopped)
        self.assertIn("Unloading Atomberg integration", logs.output[0])
        self.assertIn("Atomberg integration unloaded", logs.output[-1])


if __name__ == "__main__":
    unittest.main()
