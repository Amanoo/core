"""Matter event entities from Node events."""

from dataclasses import dataclass
from typing import Any, override

from chip.clusters import Objects as clusters
from matter_server.client.models import device_types
from matter_server.common.models import EventType, MatterNodeEvent

from homeassistant.components.automation import automations_with_entity
from homeassistant.components.event import (
    EventDeviceClass,
    EventEntity,
    EventEntityDescription,
)
from homeassistant.components.script import scripts_with_entity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.issue_registry import IssueSeverity, async_create_issue

from .const import DOMAIN
from .entity import MatterEntity, MatterEntityDescription
from .helpers import MatterConfigEntry
from .models import MatterDiscoverySchema

SwitchFeature = clusters.Switch.Bitmaps.Feature

# MatterEventEntity is deprecated in favor of MatterButtonEventEntity, which
# uses the standardized button event types from architecture discussion
# https://github.com/home-assistant/architecture/discussions/1377.
# The deprecated entity is only created for existing installs; see
# async_check_create_deprecated.
DEPRECATED_BREAKS_IN_HA_VERSION = "2026.11.0"

LEGACY_EVENT_TYPES_MAP = {
    # mapping from raw event id's to translation keys
    0: "switch_latched",  # clusters.Switch.Events.SwitchLatched
    1: "initial_press",  # clusters.Switch.Events.InitialPress
    2: "long_press",  # clusters.Switch.Events.LongPress
    3: "short_release",  # clusters.Switch.Events.ShortRelease
    4: "long_release",  # clusters.Switch.Events.LongRelease
    5: "multi_press_ongoing",  # clusters.Switch.Events.MultiPressOngoing
    6: "multi_press_complete",  # clusters.Switch.Events.MultiPressComplete
}

STANDARD_EVENT_TYPES_MAP = {
    # mapping from raw event id's to the standardized button event types
    # from architecture discussion #1377
    0: "switch_latched",  # clusters.Switch.Events.SwitchLatched
    1: "press_start",  # clusters.Switch.Events.InitialPress
    2: "long_press_start",  # clusters.Switch.Events.LongPress
    3: "press_end",  # clusters.Switch.Events.ShortRelease
    4: "long_press_end",  # clusters.Switch.Events.LongRelease
    5: "multi_press_ongoing",  # clusters.Switch.Events.MultiPressOngoing
    6: "multi_press_end",  # clusters.Switch.Events.MultiPressComplete
}

ATTR_MULTI_PRESS_COUNT = "multi_press_count"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: MatterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Matter event entities from Config Entry."""
    matter = config_entry.runtime_data.adapter

    @callback
    def async_add_entities_filtered(
        entities: list[Entity],
        update_before_add: bool = False,
    ) -> None:
        async_add_entities(
            [
                entity
                for entity in entities
                if async_check_create_deprecated(hass, entity)
            ],
            update_before_add,
        )

    matter.register_platform_handler(Platform.EVENT, async_add_entities_filtered)


@dataclass(frozen=True, kw_only=True)
class DeprecatedInfo:
    """Deprecation info for a deprecated entity description."""

    new_platform: Platform
    breaks_in_ha_version: str


@dataclass(frozen=True, kw_only=True)
class MatterEventEntityDescription(EventEntityDescription, MatterEntityDescription):
    """Describe Matter Event entities."""

    deprecated_info: DeprecatedInfo | None = None


@callback
def async_check_create_deprecated(hass: HomeAssistant, entity: Entity) -> bool:
    """Return True if the entity should be created.

    Entities without deprecated_info are always created. A deprecated
    entity is only created when it already exists in the entity registry,
    so existing installs keep working while new installs only get the
    replacement entity. Disabled registry entries are removed. Repair
    issues are created for automations and scripts that still reference
    the deprecated entity.
    """
    entity_description = entity.entity_description
    deprecated_info = getattr(entity_description, "deprecated_info", None)
    if deprecated_info is None:
        return True

    ent_reg = er.async_get(hass)
    entity_id = ent_reg.async_get_entity_id(
        Platform.EVENT, DOMAIN, entity.unique_id or ""
    )
    if entity_id is None:
        return False
    entity_entry = ent_reg.async_get(entity_id)
    if entity_entry is None:
        return False
    if entity_entry.disabled:
        ent_reg.async_remove(entity_id)
        return False

    for item in automations_with_entity(hass, entity_id) + scripts_with_entity(
        hass, entity_id
    ):
        async_create_issue(
            hass,
            DOMAIN,
            f"deprecated_entity_{entity_id}_{item}",
            breaks_in_ha_version=deprecated_info.breaks_in_ha_version,
            is_fixable=False,
            is_persistent=False,
            severity=IssueSeverity.WARNING,
            translation_key="deprecated_entity",
            translation_placeholders={
                "entity": entity_id,
                "info": item,
                "platform": str(Platform.EVENT),
                "new_platform": str(deprecated_info.new_platform),
            },
        )
    return True


class MatterEventEntity(MatterEntity, EventEntity):
    """Representation of a Matter Event entity (deprecated).

    Deprecated in favor of MatterButtonEventEntity; only created for
    existing installs, to be removed in DEPRECATED_BREAKS_IN_HA_VERSION.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize the entity."""
        super().__init__(*args, **kwargs)
        # fill the event types based on the features the switch supports
        event_types: list[str] = []
        feature_map = int(
            self.get_matter_attribute_value(clusters.Switch.Attributes.FeatureMap)
        )
        if feature_map & SwitchFeature.kLatchingSwitch:
            # a latching switch only supports switch_latched event
            event_types.append("switch_latched")
        elif feature_map & SwitchFeature.kMomentarySwitchMultiPress:
            # Momentary switch with multi press support
            # NOTE: We ignore 'multi press ongoing' as it doesn't make a lot
            # of sense and many devices do not support it.
            # Instead we report on the 'multi press complete' event with the number
            # of presses.
            max_presses_supported = self.get_matter_attribute_value(
                clusters.Switch.Attributes.MultiPressMax
            )
            max_presses_supported = min(max_presses_supported or 2, 8)
            for i in range(max_presses_supported):
                event_types.append(f"multi_press_{i + 1}")  # noqa: PERF401
        elif feature_map & SwitchFeature.kMomentarySwitch:
            # momentary switch without multi press support
            event_types.append("initial_press")
            if feature_map & SwitchFeature.kMomentarySwitchRelease:
                # momentary switch without multi press support
                # can optionally support release
                event_types.append("short_release")

        # a momentary switch can optionally support long press
        if feature_map & SwitchFeature.kMomentarySwitchLongPress:
            event_types.append("long_press")
            event_types.append("long_release")

        self._attr_event_types = event_types

    @override
    async def async_added_to_hass(self) -> None:
        """Handle being added to Home Assistant."""
        await super().async_added_to_hass()

        # subscribe to NodeEvent events
        self._unsubscribes.append(
            self.matter_client.subscribe_events(
                callback=self._on_matter_node_event,
                event_filter=EventType.NODE_EVENT,
                node_filter=self._endpoint.node.node_id,
            )
        )

    @override
    def _update_from_device(self) -> None:
        """Call when Node attribute(s) changed."""

    @callback
    def _on_matter_node_event(
        self,
        event: EventType,
        data: MatterNodeEvent,
    ) -> None:
        """Call on NodeEvent."""
        if (
            data.endpoint_id != self._endpoint.endpoint_id
            or data.cluster_id != clusters.Switch.id
        ):
            return
        if data.event_id == clusters.Switch.Events.MultiPressComplete.event_id:
            # multi press event
            presses = (data.data or {}).get("totalNumberOfPressesCounted", 1)
            event_type = f"multi_press_{presses}"
        else:
            event_type = LEGACY_EVENT_TYPES_MAP.get(data.event_id)

        if event_type is None or event_type not in self.event_types:
            # guard against unknown events and events the switch does not
            # advertise (some remotes send events that they do not report
            # as supported)
            return

        # pass the rest of the data as-is (such as the advanced Position data)
        self._trigger_event(event_type, data.data)
        self.async_write_ha_state()


class MatterButtonEventEntity(MatterEventEntity):
    """Matter button event entity with standardized event types.

    Uses the standardized button event types from architecture discussion
    #1377 and passes multi press events through while the presses are
    happening, carrying the press count as multi_press_count. This allows
    reacting live to rotary-style devices (e.g. the IKEA BILRESA scroll
    wheel) that report rotation as an accumulating multi press.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize the entity."""
        super().__init__(*args, **kwargs)
        # fill the event types based on the features the switch supports.
        # The spec is stricter about which feature combinations a device
        # may support; advertising a superset does no harm.
        event_types: list[str] = []
        feature_map = int(
            self.get_matter_attribute_value(clusters.Switch.Attributes.FeatureMap)
        )
        if feature_map & SwitchFeature.kLatchingSwitch:
            event_types.append("switch_latched")
        if feature_map & SwitchFeature.kMomentarySwitch:
            event_types.append("press_start")
        if feature_map & SwitchFeature.kMomentarySwitchRelease:
            event_types.append("press_end")
        if feature_map & SwitchFeature.kMomentarySwitchLongPress:
            event_types.append("long_press_start")
            event_types.append("long_press_end")
        if feature_map & SwitchFeature.kMomentarySwitchMultiPress:
            event_types.append("multi_press_ongoing")
            event_types.append("multi_press_end")
        self._attr_event_types = event_types

    @callback
    @override
    def _on_matter_node_event(
        self,
        event: EventType,
        data: MatterNodeEvent,
    ) -> None:
        """Call on NodeEvent."""
        if (
            data.endpoint_id != self._endpoint.endpoint_id
            or data.cluster_id != clusters.Switch.id
        ):
            return
        event_type = STANDARD_EVENT_TYPES_MAP.get(data.event_id)
        if event_type is None or event_type not in self.event_types:
            # guard against unknown events and events the switch does not
            # advertise (some remotes send events that they do not report
            # as supported)
            return

        # copy the event payload before enriching it: it is shared with
        # other subscribers
        event_data: dict[str, Any] = dict(data.data) if data.data else {}
        if data.event_id == clusters.Switch.Events.MultiPressOngoing.event_id:
            event_data[ATTR_MULTI_PRESS_COUNT] = event_data.get(
                "currentNumberOfPressesCounted", 1
            )
        elif data.event_id == clusters.Switch.Events.MultiPressComplete.event_id:
            event_data[ATTR_MULTI_PRESS_COUNT] = event_data.get(
                "totalNumberOfPressesCounted", 1
            )

        self._trigger_event(event_type, event_data)
        self.async_write_ha_state()


# Discovery schema(s) to map Matter Attributes to HA entities
DISCOVERY_SCHEMAS = [
    MatterDiscoverySchema(
        platform=Platform.EVENT,
        entity_description=MatterEventEntityDescription(
            key="GenericSwitch",
            device_class=EventDeviceClass.BUTTON,
            translation_key="button",
            deprecated_info=DeprecatedInfo(
                new_platform=Platform.EVENT,
                breaks_in_ha_version=DEPRECATED_BREAKS_IN_HA_VERSION,
            ),
        ),
        entity_class=MatterEventEntity,
        required_attributes=(
            clusters.Switch.Attributes.CurrentPosition,
            clusters.Switch.Attributes.FeatureMap,
        ),
        device_type=(
            device_types.Doorbell,
            device_types.GenericSwitch,
        ),
        optional_attributes=(
            clusters.Switch.Attributes.NumberOfPositions,
            clusters.FixedLabel.Attributes.LabelList,
        ),
        allow_multi=True,  # also used for sensor (current position) entity
    ),
    MatterDiscoverySchema(
        platform=Platform.EVENT,
        entity_description=MatterEventEntityDescription(
            key="GenericSwitchButton",
            device_class=EventDeviceClass.BUTTON,
            translation_key="button",
        ),
        entity_class=MatterButtonEventEntity,
        required_attributes=(
            clusters.Switch.Attributes.CurrentPosition,
            clusters.Switch.Attributes.FeatureMap,
        ),
        device_type=(
            device_types.Doorbell,
            device_types.GenericSwitch,
        ),
        optional_attributes=(
            clusters.Switch.Attributes.NumberOfPositions,
            clusters.FixedLabel.Attributes.LabelList,
        ),
        allow_multi=True,
    ),
]
