"""Tests for the sticky (restored) Clockify select entities."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.clockify.select import (
    SELECTED_ID_ATTR,
    ClockifyPersonalClientSelect,
    ClockifyProjectSelect,
    ClockifyTaskSelect,
    ClockifyWorkProjectSelect,
)


@pytest.fixture
def coordinator():
    coordinator = MagicMock()
    coordinator.data = {
        "projects": {"p1": "Crefo", "p2": "Violin"},
        "clients": {"c1": "itestra", "c2": "Me"},
        "tasks": {"t1": "Review"},
    }
    coordinator.selected_project_id = None
    coordinator.work_project_id = None
    coordinator.personal_client_id = None
    coordinator.selected_task_id = None
    coordinator.async_refresh_tasks = AsyncMock()
    return coordinator


def _make(cls, coordinator, last_state=None):
    entry = SimpleNamespace(entry_id="e1")
    entity = cls(coordinator, entry)
    entity.async_get_last_state = AsyncMock(return_value=last_state)
    entity.async_write_ha_state = MagicMock()
    return entity


def _state(state, **attrs):
    return SimpleNamespace(state=state, attributes=attrs)


async def _add(entity):
    with patch(
        "homeassistant.helpers.update_coordinator.CoordinatorEntity.async_added_to_hass",
        new=AsyncMock(),
    ):
        await entity.async_added_to_hass()


async def test_select_writes_coordinator_and_exposes_id(coordinator):
    entity = _make(ClockifyWorkProjectSelect, coordinator)
    await entity.async_select_option("Violin")
    assert coordinator.work_project_id == "p2"
    assert entity.current_option == "Violin"
    assert entity.extra_state_attributes == {SELECTED_ID_ATTR: "p2"}


async def test_restores_by_id(coordinator):
    entity = _make(
        ClockifyWorkProjectSelect, coordinator, _state("Old name", **{SELECTED_ID_ATTR: "p1"})
    )
    await _add(entity)
    assert coordinator.work_project_id == "p1"
    assert entity.current_option == "Crefo"


async def test_restores_by_name_for_states_saved_before_the_id(coordinator):
    entity = _make(ClockifyPersonalClientSelect, coordinator, _state("Me"))
    await _add(entity)
    assert coordinator.personal_client_id == "c2"
    assert entity.current_option == "Me"


async def test_nothing_to_restore(coordinator):
    entity = _make(ClockifyWorkProjectSelect, coordinator, _state("unknown"))
    await _add(entity)
    assert coordinator.work_project_id is None
    assert entity.current_option is None


async def test_restored_project_fetches_its_tasks(coordinator):
    entity = _make(
        ClockifyProjectSelect, coordinator, _state("Crefo", **{SELECTED_ID_ATTR: "p1"})
    )
    await _add(entity)
    assert coordinator.selected_project_id == "p1"
    coordinator.async_refresh_tasks.assert_awaited_once()


async def test_restored_task_is_kept_until_tasks_are_loaded(coordinator):
    coordinator.data["tasks"] = {}
    entity = _make(
        ClockifyTaskSelect, coordinator, _state("Review", **{SELECTED_ID_ATTR: "t1"})
    )
    await _add(entity)
    assert coordinator.selected_task_id == "t1"
    assert entity.current_option is None
    coordinator.data["tasks"] = {"t1": "Review"}
    assert entity.current_option == "Review"
