"""Test Matter Event entities."""

from unittest.mock import MagicMock

from matter_server.client.models.node import MatterNode
from matter_server.common.models import EventType, MatterNodeEvent
import pytest
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.event import ATTR_EVENT_TYPE, ATTR_EVENT_TYPES
from homeassistant.components.matter.const import DOMAIN
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from .common import (
    setup_integration_with_node_fixture,
    snapshot_matter_entities,
    trigger_subscription_callback,
)


def switch_event(node_id: int, event_id: int, data: dict | None) -> MatterNodeEvent:
    """Build a Switch cluster NodeEvent."""
    return MatterNodeEvent(
        node_id=node_id,
        endpoint_id=1,
        cluster_id=59,
        event_id=event_id,
        event_number=0,
        priority=1,
        timestamp=0,
        timestamp_type=0,
        data=data,
    )


@pytest.mark.usefixtures("matter_devices")
async def test_events(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test events."""
    snapshot_matter_entities(hass, entity_registry, snapshot, Platform.EVENT)


@pytest.mark.parametrize("node_fixture", ["mock_generic_switch"])
async def test_generic_switch_node(
    hass: HomeAssistant,
    matter_client: MagicMock,
    matter_node: MatterNode,
) -> None:
    """Test the button event entity for a GenericSwitch node."""
    state = hass.states.get("event.mock_generic_switch_button")
    assert state
    assert state.state == "unknown"
    assert state.name == "Mock Generic Switch Button"
    # standardized event types from featuremap 14 (0b1110)
    assert state.attributes[ATTR_EVENT_TYPES] == [
        "press_start",
        "press_end",
        "long_press_start",
        "long_press_end",
    ]
    # trigger firing a new event from the device
    await trigger_subscription_callback(
        hass,
        matter_client,
        EventType.NODE_EVENT,
        switch_event(matter_node.node_id, 1, None),  # InitialPress
    )
    state = hass.states.get("event.mock_generic_switch_button")
    assert state.attributes[ATTR_EVENT_TYPE] == "press_start"


@pytest.mark.parametrize("node_fixture", ["mock_generic_switch_multi"])
async def test_generic_switch_multi_node(
    hass: HomeAssistant,
    matter_client: MagicMock,
    matter_node: MatterNode,
) -> None:
    """Test the button event entity for a multi-press GenericSwitch node."""
    state_button_1 = hass.states.get("event.mock_generic_switch_button_1")
    assert state_button_1
    assert state_button_1.state == "unknown"
    # name should be 'DeviceName Button (1)'
    assert state_button_1.name == "Mock Generic Switch Button (1)"
    # standardized event types from featuremap 30 (0b11110); the press
    # count is event data now, so MultiPressMax no longer fans out into
    # multi_press_N event types
    assert state_button_1.attributes[ATTR_EVENT_TYPES] == [
        "press_start",
        "press_end",
        "long_press_start",
        "long_press_end",
        "multi_press_ongoing",
        "multi_press_end",
    ]

    # multi press events are passed through while the presses happen,
    # carrying the running count
    await trigger_subscription_callback(
        hass,
        matter_client,
        EventType.NODE_EVENT,
        switch_event(
            matter_node.node_id, 5, {"currentNumberOfPressesCounted": 2}
        ),  # MultiPressOngoing
    )
    state = hass.states.get("event.mock_generic_switch_button_1")
    assert state.attributes[ATTR_EVENT_TYPE] == "multi_press_ongoing"
    assert state.attributes["multi_press_count"] == 2

    # the completion carries the total count
    await trigger_subscription_callback(
        hass,
        matter_client,
        EventType.NODE_EVENT,
        switch_event(
            matter_node.node_id, 6, {"totalNumberOfPressesCounted": 2}
        ),  # MultiPressComplete
    )
    state = hass.states.get("event.mock_generic_switch_button_1")
    assert state.attributes[ATTR_EVENT_TYPE] == "multi_press_end"
    assert state.attributes["multi_press_count"] == 2

    # counts above MultiPressMax are no longer discarded (issue #159452)
    await trigger_subscription_callback(
        hass,
        matter_client,
        EventType.NODE_EVENT,
        switch_event(matter_node.node_id, 6, {"totalNumberOfPressesCounted": 18}),
    )
    state = hass.states.get("event.mock_generic_switch_button_1")
    assert state.attributes[ATTR_EVENT_TYPE] == "multi_press_end"
    assert state.attributes["multi_press_count"] == 18


async def test_deprecated_entity_not_created_on_fresh_install(
    hass: HomeAssistant,
    matter_client: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that the deprecated entity is not created on fresh installs."""
    await setup_integration_with_node_fixture(
        hass, "mock_generic_switch", matter_client
    )
    # only the new (standardized) button entity exists
    entries = [
        entry
        for entry in entity_registry.entities.values()
        if entry.domain == Platform.EVENT
    ]
    assert len(entries) == 1
    assert entries[0].unique_id.endswith("-GenericSwitchButton-59-1")


async def test_deprecated_entity_created_for_existing_install(
    hass: HomeAssistant,
    matter_client: MagicMock,
    entity_registry: er.EntityRegistry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Test that existing installs keep the deprecated entity."""
    # pre-populate the registry as if the entity existed before the upgrade;
    # unique_id format per the existing test_event.ambr snapshots
    entity_registry.async_get_or_create(
        Platform.EVENT,
        DOMAIN,
        "00000000000004D2-0000000000000001-MatterNodeDevice-1-GenericSwitch-59-1",
        suggested_object_id="mock_generic_switch_button",
    )
    await setup_integration_with_node_fixture(
        hass, "mock_generic_switch", matter_client
    )
    unique_ids = {
        entry.unique_id
        for entry in entity_registry.entities.values()
        if entry.domain == Platform.EVENT
    }
    # both the deprecated and the new entity exist
    assert (
        "00000000000004D2-0000000000000001-MatterNodeDevice-1-GenericSwitch-59-1"
        in unique_ids
    )
    assert any(uid.endswith("-GenericSwitchButton-59-1") for uid in unique_ids)
