"""Tests for the Clockify coordinator's request budgeting."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.clockify.api import ClockifyRateLimitError
from custom_components.clockify.const import RATE_LIMIT_BACKOFF
from custom_components.clockify.coordinator import ClockifyDataUpdateCoordinator

# Wednesday
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)


def _entry(entry_id, start, end="set"):
    if end == "set":
        end = (start + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": entry_id,
        "timeInterval": {"start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end},
    }


@pytest.fixture
def client():
    client = MagicMock()
    client.get_projects = AsyncMock(return_value=[{"id": "p1", "name": "Proj", "clientId": "c1"}])
    client.get_clients = AsyncMock(return_value=[{"id": "c1", "name": "Client"}])
    client.get_tasks = AsyncMock(return_value=[{"id": "t1", "name": "Task"}])
    client.get_recent_entries = AsyncMock(return_value=[])
    client.get_entries_since = AsyncMock(return_value=[])
    return client


@pytest.fixture
def coordinator(client):
    with patch(
        "homeassistant.helpers.update_coordinator.DataUpdateCoordinator.__init__",
        return_value=None,
    ):
        coordinator = ClockifyDataUpdateCoordinator(MagicMock(), client, "ws1", "u1", 300)
    coordinator.data = None
    return coordinator


@pytest.fixture(autouse=True)
def frozen_now():
    with patch("custom_components.clockify.coordinator.datetime", wraps=datetime) as dt:
        dt.now = MagicMock(return_value=NOW)
        yield dt


async def test_poll_slices_one_request(coordinator, client):
    running = _entry("run", NOW - timedelta(minutes=30), end=None)
    today = _entry("today", NOW - timedelta(hours=3))
    yesterday = _entry("yest", NOW - timedelta(days=1))
    monday = _entry("mon", NOW - timedelta(days=2))
    client.get_entries_since.return_value = [running, today, yesterday, monday]

    data = await coordinator._async_update_data()

    assert client.get_entries_since.call_args[0][2] == datetime(2026, 10, 12, tzinfo=timezone.utc)
    assert data["running"] == running
    assert data["today"] == [running, today]
    assert data["yesterday"] == [yesterday]
    assert data["week"] == [running, today, yesterday, monday]
    assert data["projects"] == {"p1": "Proj"}
    assert data["project_details"]["p1"]["client_name"] == "Client"


async def test_monday_range_includes_sunday(coordinator, client, frozen_now):
    frozen_now.now.return_value = datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc)
    sunday = _entry("sun", datetime(2026, 10, 11, 15, 0, tzinfo=timezone.utc))
    client.get_entries_since.return_value = [sunday]

    data = await coordinator._async_update_data()

    assert client.get_entries_since.call_args[0][2] == datetime(2026, 10, 11, tzinfo=timezone.utc)
    assert data["yesterday"] == [sunday]
    assert data["week"] == []


async def test_metadata_and_older_entries_are_cached(coordinator, client):
    older = _entry("old", NOW - timedelta(days=20))
    client.get_recent_entries.return_value = [older]
    client.get_entries_since.return_value = [_entry("today", NOW - timedelta(hours=1))]

    first = await coordinator._async_update_data()
    second = await coordinator._async_update_data()

    assert [e["id"] for e in second["recent"]] == ["today", "old"]
    assert first["recent"] == second["recent"]
    assert client.get_projects.await_count == 1
    assert client.get_clients.await_count == 1
    assert client.get_recent_entries.await_count == 1
    assert client.get_entries_since.await_count == 2


async def test_recent_skips_extra_request_when_week_is_full(coordinator, client):
    client.get_entries_since.return_value = [
        _entry(f"e{i}", NOW - timedelta(hours=i + 1)) for i in range(12)
    ]

    data = await coordinator._async_update_data()

    assert len(data["recent"]) == 10
    client.get_recent_entries.assert_not_awaited()


async def test_tasks_fetched_only_when_project_changes(coordinator, client):
    coordinator.selected_project_id = "p1"
    await coordinator._async_update_data()
    data = await coordinator._async_update_data()

    assert data["tasks"] == {"t1": "Task"}
    assert client.get_tasks.await_count == 1


async def test_rate_limit_keeps_data_and_backs_off(coordinator, client, frozen_now):
    coordinator.data = await coordinator._async_update_data()
    client.get_entries_since.side_effect = ClockifyRateLimitError(None)

    data = await coordinator._async_update_data()

    assert data is coordinator.data
    assert coordinator.update_interval == timedelta(seconds=RATE_LIMIT_BACKOFF)

    # Still inside the back-off window: no request at all.
    calls = client.get_entries_since.await_count
    await coordinator._async_update_data()
    assert client.get_entries_since.await_count == calls

    # After the window, polling resumes at the normal interval.
    client.get_entries_since.side_effect = None
    frozen_now.now.return_value = NOW + timedelta(seconds=RATE_LIMIT_BACKOFF + 1)
    await coordinator._async_update_data()
    assert client.get_entries_since.await_count == calls + 1
    assert coordinator.update_interval == timedelta(seconds=300)


async def test_rate_limit_without_data_raises(coordinator, client):
    from homeassistant.helpers.update_coordinator import UpdateFailed

    client.get_projects.side_effect = ClockifyRateLimitError(60)

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    assert coordinator.update_interval == timedelta(seconds=300)
