from datetime import datetime, timedelta, timezone
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ClockifyApiClient, ClockifyRateLimitError
from .const import (
    DEFAULT_SCAN_INTERVAL,
    METADATA_REFRESH_INTERVAL,
    RATE_LIMIT_BACKOFF,
    RECENT_ENTRIES_LIMIT,
)

_LOGGER = logging.getLogger(__name__)


def _entry_start(entry: dict) -> datetime | None:
    start = (entry.get("timeInterval") or {}).get("start")
    return dt_util.parse_datetime(start) if start else None


class ClockifyDataUpdateCoordinator(DataUpdateCoordinator):
    """Polls Clockify with as few requests as possible.

    Free-plan workspaces get 30 API requests per hour, so a regular poll is a
    single "entries since the start of this week (or yesterday)" request; the
    running/today/yesterday/week/recent views are all sliced out of it.
    Projects, clients and tasks are cached and only refetched occasionally.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        client: ClockifyApiClient,
        workspace_id: str,
        user_id: str,
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Clockify",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.workspace_id = workspace_id
        self.user_id = user_id
        self.scan_interval = timedelta(seconds=scan_interval)
        self.selected_project_id: str | None = None
        self.work_project_id: str | None = None
        self.personal_project_id: str | None = None
        self.selected_recent_index: int | None = None
        self.selected_task_id: str | None = None
        self.work_client_id: str | None = None
        self.personal_client_id: str | None = None

        self._metadata: dict | None = None
        self._metadata_fetched: datetime | None = None
        self._tasks: dict[str, str] = {}
        self._tasks_project_id: str | None = None
        self._older_entries: list[dict] | None = None
        self._older_range_start: datetime | None = None
        self._rate_limited_until: datetime | None = None

    def set_scan_interval(self, seconds: int) -> None:
        self.scan_interval = timedelta(seconds=seconds)
        if self._rate_limited_until is None:
            self.update_interval = self.scan_interval

    def _handle_rate_limit(self, err: ClockifyRateLimitError) -> None:
        backoff = timedelta(seconds=err.retry_after or RATE_LIMIT_BACKOFF)
        self._rate_limited_until = datetime.now(timezone.utc) + backoff
        # Push the next scheduled poll out instead of hammering the API.
        self.update_interval = max(backoff, self.scan_interval)
        _LOGGER.warning(
            "Clockify API rate limit hit; pausing requests for %s", backoff
        )

    def _is_rate_limited(self) -> bool:
        if self._rate_limited_until is None:
            return False
        if datetime.now(timezone.utc) < self._rate_limited_until:
            return True
        self._rate_limited_until = None
        self.update_interval = self.scan_interval
        return False

    async def async_refresh_tasks(self) -> None:
        """Fetch tasks for the selected project without a full poll."""
        if self.data is None or self._is_rate_limited():
            return
        try:
            await self._ensure_tasks()
        except ClockifyRateLimitError as err:
            self._handle_rate_limit(err)
            return
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Error fetching Clockify tasks: %s", err)
            return
        self.async_set_updated_data({**self.data, "tasks": dict(self._tasks)})

    async def _ensure_tasks(self) -> None:
        if self.selected_project_id == self._tasks_project_id:
            return
        tasks = (
            await self.client.get_tasks(self.workspace_id, self.selected_project_id)
            if self.selected_project_id
            else []
        )
        self._tasks = {t["id"]: t["name"] for t in tasks}
        self._tasks_project_id = self.selected_project_id

    async def _ensure_metadata(self, now: datetime) -> bool:
        """Refetch projects/clients when stale. Returns True if refetched."""
        if self._metadata is not None and now - self._metadata_fetched < timedelta(
            seconds=METADATA_REFRESH_INTERVAL
        ):
            return False
        projects = await self.client.get_projects(self.workspace_id)
        clients = await self.client.get_clients(self.workspace_id)

        clients_map = {c["id"]: c["name"] for c in clients}
        self._metadata = {
            "projects": {p["id"]: p["name"] for p in projects},
            "project_details": {
                p["id"]: {
                    "client_id": p.get("clientId"),
                    "client_name": clients_map.get(p.get("clientId")),
                    "color": p.get("color"),
                    "billable": p.get("billable", False),
                    "archived": p.get("archived", False),
                }
                for p in projects
            },
            "clients": clients_map,
        }
        self._metadata_fetched = now
        return True

    async def _async_update_data(self) -> dict:
        if self._is_rate_limited():
            if self.data is not None:
                return self.data
            raise UpdateFailed("Clockify API rate limit exceeded; waiting to retry")

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday_start = today_start - timedelta(days=1)
        week_start = today_start - timedelta(days=today_start.weekday())
        range_start = min(week_start, yesterday_start)

        try:
            metadata_refreshed = await self._ensure_metadata(now)
            await self._ensure_tasks()
            entries = await self.client.get_entries_since(
                self.workspace_id, self.user_id, range_start
            )
            # Only look further back for "recent" when this week is too sparse,
            # and cache those older entries — they rarely change.
            if len(entries) < RECENT_ENTRIES_LIMIT and (
                self._older_entries is None
                or metadata_refreshed
                or self._older_range_start != range_start
            ):
                fetched = await self.client.get_recent_entries(
                    self.workspace_id, self.user_id, RECENT_ENTRIES_LIMIT
                )
                self._older_entries = [
                    e for e in fetched if (s := _entry_start(e)) and s < range_start
                ]
                self._older_range_start = range_start
        except ClockifyRateLimitError as err:
            self._handle_rate_limit(err)
            if self.data is not None:
                # Keep entities available with the last known data.
                return self.data
            raise UpdateFailed(f"Clockify API rate limit exceeded: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Error communicating with Clockify API: {err}") from err

        def started_between(entry: dict, start: datetime, end: datetime | None = None) -> bool:
            s = _entry_start(entry)
            return s is not None and s >= start and (end is None or s < end)

        running = next(
            (e for e in entries if not (e.get("timeInterval") or {}).get("end")),
            None,
        )
        recent = (entries + (self._older_entries or []))[:RECENT_ENTRIES_LIMIT]

        return {
            "running": running,
            "recent": recent,
            "today": [e for e in entries if started_between(e, today_start)],
            "yesterday": [
                e for e in entries if started_between(e, yesterday_start, today_start)
            ],
            "week": [e for e in entries if started_between(e, week_start)],
            **self._metadata,
            "tasks": dict(self._tasks),
        }
