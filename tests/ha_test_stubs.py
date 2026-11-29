"""Minimal Home Assistant modules for exercising entities without HA installed."""

from __future__ import annotations

import importlib.util
import sys
from copy import deepcopy
from enum import Enum, IntFlag
from types import ModuleType
from typing import Callable


def ensure_homeassistant_modules() -> None:
    """Install import-compatible stubs only when Home Assistant is unavailable."""
    if "homeassistant" in sys.modules:
        return
    try:
        if importlib.util.find_spec("homeassistant") is not None:
            return
    except (ImportError, ValueError):
        return

    homeassistant = ModuleType("homeassistant")
    homeassistant.__path__ = []
    core = ModuleType("homeassistant.core")
    core.HomeAssistant = type("HomeAssistant", (), {})

    helpers = ModuleType("homeassistant.helpers")
    helpers.__path__ = []
    config_validation = ModuleType("homeassistant.helpers.config_validation")
    config_validation.config_entry_only_config_schema = lambda domain: domain
    event = ModuleType("homeassistant.helpers.event")
    event.async_track_time_interval = lambda *_args, **_kwargs: lambda: None
    device_registry = ModuleType("homeassistant.helpers.device_registry")
    device_registry.DeviceInfo = dict
    entity = ModuleType("homeassistant.helpers.entity")

    class Entity:
        def __init__(self) -> None:
            self._on_remove = []

        def async_on_remove(self, callback: Callable[[], None]) -> None:
            if not hasattr(self, "_on_remove"):
                self._on_remove = []
            self._on_remove.append(callback)

        def async_write_ha_state(self) -> None:
            pass

        @property
        def unique_id(self) -> str | None:
            return getattr(self, "_attr_unique_id", None)

    entity.Entity = Entity

    class EntityCategory(str, Enum):
        DIAGNOSTIC = "diagnostic"

    entity.EntityCategory = EntityCategory
    entity_platform = ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = Callable
    storage = ModuleType("homeassistant.helpers.storage")

    class Store:
        _stored_data: dict[str, object] = {}

        def __init__(self, _hass, _version: int, key: str) -> None:
            self.key = key

        async def async_load(self):
            return deepcopy(self._stored_data.get(self.key))

        async def async_save(self, data) -> None:
            self._stored_data[self.key] = deepcopy(data)

        def async_delay_save(self, data_func, delay: int = 1) -> None:
            del delay
            self._stored_data[self.key] = deepcopy(data_func())

    storage.Store = Store

    components = ModuleType("homeassistant.components")
    components.__path__ = []
    light = ModuleType("homeassistant.components.light")

    class ColorMode(str, Enum):
        ONOFF = "onoff"
        BRIGHTNESS = "brightness"

    class LightEntityFeature(IntFlag):
        EFFECT = 1

    class LightEntity(Entity):
        pass

    number = ModuleType("homeassistant.components.number")

    class NumberMode(str, Enum):
        AUTO = "auto"
        BOX = "box"
        SLIDER = "slider"

    class NumberEntity(Entity):
        pass

    number.NumberEntity = NumberEntity
    number.NumberMode = NumberMode

    sensor = ModuleType("homeassistant.components.sensor")

    class SensorDeviceClass(str, Enum):
        DURATION = "duration"
        ENERGY = "energy"
        ENUM = "enum"

    class SensorStateClass(str, Enum):
        TOTAL_INCREASING = "total_increasing"

    class SensorEntity(Entity):
        pass

    sensor.SensorDeviceClass = SensorDeviceClass
    sensor.SensorEntity = SensorEntity
    sensor.SensorStateClass = SensorStateClass

    frontend = ModuleType("homeassistant.components.frontend")
    frontend.add_extra_js_url = lambda hass, url: hass.data.setdefault(
        "extra_js_urls", []
    ).append(url)
    http = ModuleType("homeassistant.components.http")

    class StaticPathConfig:
        def __init__(
            self, url_path: str, path: str, cache_headers: bool = True
        ) -> None:
            self.url_path = url_path
            self.path = path
            self.cache_headers = cache_headers

    http.StaticPathConfig = StaticPathConfig

    light.ColorMode = ColorMode
    light.LightEntity = LightEntity
    light.LightEntityFeature = LightEntityFeature

    fan = ModuleType("homeassistant.components.fan")

    class FanEntityFeature(IntFlag):
        SET_SPEED = 1
        TURN_ON = 2
        TURN_OFF = 4

    class FanEntity(Entity):
        pass

    fan.FanEntity = FanEntity
    fan.FanEntityFeature = FanEntityFeature

    config_entries = ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = type("ConfigEntry", (), {})
    const = ModuleType("homeassistant.const")
    const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"
    exceptions = ModuleType("homeassistant.exceptions")

    class ConfigEntryNotReady(Exception):
        pass

    exceptions.ConfigEntryNotReady = ConfigEntryNotReady

    homeassistant.core = core
    homeassistant.helpers = helpers
    homeassistant.components = components
    helpers.event = event
    helpers.config_validation = config_validation
    helpers.device_registry = device_registry
    helpers.entity = entity
    helpers.entity_platform = entity_platform
    helpers.storage = storage
    components.light = light
    components.fan = fan
    components.number = number
    components.sensor = sensor
    components.frontend = frontend
    components.http = http
    homeassistant.config_entries = config_entries
    homeassistant.const = const
    homeassistant.exceptions = exceptions

    sys.modules.update(
        {
            "homeassistant": homeassistant,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.event": event,
            "homeassistant.helpers.config_validation": config_validation,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity": entity,
            "homeassistant.helpers.entity_platform": entity_platform,
            "homeassistant.helpers.storage": storage,
            "homeassistant.components": components,
            "homeassistant.components.light": light,
            "homeassistant.components.fan": fan,
            "homeassistant.components.number": number,
            "homeassistant.components.sensor": sensor,
            "homeassistant.components.frontend": frontend,
            "homeassistant.components.http": http,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.exceptions": exceptions,
        }
    )
