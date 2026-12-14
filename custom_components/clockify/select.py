from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ClockifyDataUpdateCoordinator


def _device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Clockify",
        manufacturer="Clockify",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: ClockifyDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ClockifyProjectSelect(coordinator, entry),
        ClockifyWorkProjectSelect(coordinator, entry),
        ClockifyPersonalProjectSelect(coordinator, entry),
        ClockifyRecentEntrySelect(coordinator, entry),
        ClockifyTaskSelect(coordinator, entry),
        ClockifyWorkClientSelect(coordinator, entry),
        ClockifyPersonalClientSelect(coordinator, entry),
    ])


SELECTED_ID_ATTR = "selected_id"


class ClockifyStickySelect(CoordinatorEntity, SelectEntity, RestoreEntity):
    """Picks one item (project, client or task) by name and keeps its id.

    The id is written to the coordinator attribute named by ``_coordinator_attr``,
    where sensors and service handlers read it. It is also exposed as the
    ``selected_id`` state attribute so Home Assistant restores the pick after a
    restart or a reload of the integration instead of starting empty.
    """

    _data_key: str
    _coordinator_attr: str
    _unique_suffix: str

    def __init__(
        self, coordinator: ClockifyDataUpdateCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{self._unique_suffix}"
        self._attr_has_entity_name = True
        self._attr_device_info = _device_info(entry)
        self._selected_id: str | None = None

    @property
    def _items(self) -> dict[str, str]:
        if not self.coordinator.data:
            return {}
        return self.coordinator.data.get(self._data_key, {})

    @property
    def options(self) -> list[str]:
        return list(self._items.values())

    @property
    def current_option(self) -> str | None:
        if not self._selected_id:
            return None
        return self._items.get(self._selected_id)

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {SELECTED_ID_ATTR: self._selected_id}

    def _set_selected(self, item_id: str | None) -> None:
        self._selected_id = item_id
        setattr(self.coordinator, self._coordinator_attr, item_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        item_id = last.attributes.get(SELECTED_ID_ATTR)
        if not item_id:
            # States saved before the id was exposed: fall back to the name.
            item_id = next(
                (i for i, name in self._items.items() if name == last.state), None
            )
        if item_id:
            self._set_selected(item_id)
            await self._async_after_select()

    async def async_select_option(self, option: str) -> None:
        for item_id, name in self._items.items():
            if name == option:
                self._set_selected(item_id)
                break
        self.async_write_ha_state()
        await self._async_after_select()

    async def _async_after_select(self) -> None:
        """Hook for selects whose choice needs follow-up work."""


class ClockifyProjectSelect(ClockifyStickySelect):
    _attr_name = "Project"
    _attr_icon = "mdi:folder-outline"
    _data_key = "projects"
    _coordinator_attr = "selected_project_id"
    _unique_suffix = "project_select"

    async def _async_after_select(self) -> None:
        # The task list depends on the project.
        await self.coordinator.async_refresh_tasks()


class ClockifyWorkProjectSelect(ClockifyStickySelect):
    _attr_name = "Work Project"
    _attr_icon = "mdi:briefcase-outline"
    _data_key = "projects"
    _coordinator_attr = "work_project_id"
    _unique_suffix = "work_project_select"


class ClockifyPersonalProjectSelect(ClockifyStickySelect):
    _attr_name = "Personal Project"
    _attr_icon = "mdi:account-outline"
    _data_key = "projects"
    _coordinator_attr = "personal_project_id"
    _unique_suffix = "personal_project_select"


class ClockifyTaskSelect(ClockifyStickySelect):
    """Lets the user pick a task from the project selected in the Project select entity."""

    _attr_name = "Task"
    _attr_icon = "mdi:checkbox-marked-outline"
    _data_key = "tasks"
    _coordinator_attr = "selected_task_id"
    _unique_suffix = "task_select"


class ClockifyWorkClientSelect(ClockifyStickySelect):
    _attr_name = "Work Client"
    _attr_icon = "mdi:domain"
    _data_key = "clients"
    _coordinator_attr = "work_client_id"
    _unique_suffix = "work_client_select"


class ClockifyPersonalClientSelect(ClockifyStickySelect):
    _attr_name = "Personal Client"
    _attr_icon = "mdi:domain"
    _data_key = "clients"
    _coordinator_attr = "personal_client_id"
    _unique_suffix = "personal_client_select"


class ClockifyRecentEntrySelect(CoordinatorEntity, SelectEntity):
    def __init__(
        self, coordinator: ClockifyDataUpdateCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_recent_entry_select"
        self._attr_has_entity_name = True
        self._attr_name = "Recent Entry"
        self._attr_icon = "mdi:history"
        self._attr_device_info = _device_info(entry)
        self._selected_index: int | None = None

    def _entry_label(self, entry: dict, index: int) -> str:
        description = entry.get("description") or "No description"
        project_id = entry.get("projectId")
        projects = self.coordinator.data.get("projects", {})
        project_name = projects.get(project_id, "") if project_id else ""
        if project_name:
            return f"{project_name} — {description}"
        return description

    @property
    def _recent_entries(self) -> list[dict]:
        if not self.coordinator.data:
            return []
        return self.coordinator.data.get("recent", [])

    @property
    def options(self) -> list[str]:
        return [
            self._entry_label(entry, i)
            for i, entry in enumerate(self._recent_entries)
        ]

    @property
    def current_option(self) -> str | None:
        entries = self._recent_entries
        if self._selected_index is None or self._selected_index >= len(entries):
            return None
        return self._entry_label(entries[self._selected_index], self._selected_index)

    async def async_select_option(self, option: str) -> None:
        for i, entry in enumerate(self._recent_entries):
            if self._entry_label(entry, i) == option:
                self._selected_index = i
                self.coordinator.selected_recent_index = i
                break
        self.async_write_ha_state()
