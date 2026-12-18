"""Status-filter service and HTTP tests using isolated JSON storage."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import TaskStatus
from app.service import list_tasks


def make_task(task_id: int, status: str) -> dict[str, Any]:
    """Create a complete record with deterministic timestamps."""
    return {
        "id": task_id,
        "title": f"Launch task {task_id}",
        "description": "Launch preparation",
        "status": status,
        "priority": "medium",
        "created_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-02T00:00:00Z" if status == "done" else None,
    }


class IsolatedStorageTestCase(unittest.TestCase):
    """Redirect storage before accessing tasks; never touch repository data."""

    def setUp(self) -> None:
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.data_file = Path(temporary_directory.name) / "tasks.json"
        self.storage_patch = patch("app.store.DATA_FILE", self.data_file)
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        # Interleave statuses and use nonsequential IDs to detect reordering.
        self.tasks = [
            make_task(9, "done"),
            make_task(4, "open"),
            make_task(7, "done"),
            make_task(2, "open"),
        ]
        self.write_tasks(self.tasks)

    def write_tasks(self, tasks: list[dict[str, Any]]) -> None:
        self.data_file.write_text(json.dumps(tasks), encoding="utf-8")


class StatusFilterServiceTests(IsolatedStorageTestCase):
    def test_omitted_status_returns_all_records_in_original_order(self) -> None:
        self.assertEqual(list_tasks(), self.tasks)

    def test_explicit_none_returns_all_records(self) -> None:
        self.assertEqual(list_tasks(status=None), self.tasks)

    def test_open_returns_only_open_records_in_original_order(self) -> None:
        self.assertEqual(list_tasks(status="open"), [self.tasks[1], self.tasks[3]])

    def test_done_returns_only_done_records_in_original_order(self) -> None:
        self.assertEqual(list_tasks(status="done"), [self.tasks[0], self.tasks[2]])

    def test_status_enums_from_api_match_stored_strings(self) -> None:
        for status, expected in (
            (TaskStatus.open, [self.tasks[1], self.tasks[3]]),
            (TaskStatus.done, [self.tasks[0], self.tasks[2]]),
        ):
            with self.subTest(status=status):
                self.assertEqual(list_tasks(status=status), expected)

    def test_empty_storage_returns_empty_for_every_supported_filter(self) -> None:
        self.write_tasks([])
        for status in (None, "open", "done"):
            with self.subTest(status=status):
                self.assertEqual(list_tasks(status=status), [])

    def test_missing_storage_returns_empty(self) -> None:
        self.data_file.unlink()
        for status in (None, "open", "done"):
            with self.subTest(status=status):
                self.assertEqual(list_tasks(status=status), [])
        self.assertFalse(self.data_file.exists())

    def test_homogeneous_and_single_record_datasets(self) -> None:
        for stored_status in ("open", "done"):
            for count in (1, 3):
                records = [make_task(i, stored_status) for i in range(1, count + 1)]
                self.write_tasks(records)
                for requested_status in (None, "open", "done"):
                    with self.subTest(stored=stored_status, count=count, requested=requested_status):
                        expected = records if requested_status in (None, stored_status) else []
                        self.assertEqual(list_tasks(status=requested_status), expected)

    def test_filter_does_not_mutate_loaded_records_or_save(self) -> None:
        records = deepcopy(self.tasks)
        original = deepcopy(records)
        with patch("app.service.load_tasks", return_value=records), patch("app.service.save_tasks") as save:
            list_tasks(status="open")
            list_tasks(status="done")
        self.assertEqual(records, original)
        save.assert_not_called()

    def test_successive_filters_do_not_leak_state(self) -> None:
        self.assertEqual(list_tasks(status="open"), [self.tasks[1], self.tasks[3]])
        self.assertEqual(list_tasks(status="done"), [self.tasks[0], self.tasks[2]])
        self.assertEqual(list_tasks(), self.tasks)


class StatusFilterApiTests(IsolatedStorageTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = self.enterContext(TestClient(app))

    def assert_records(self, query: str, expected: list[dict[str, Any]]) -> None:
        response = self.client.get("/tasks" + query)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), expected)

    def test_omitted_status_returns_all_records(self) -> None:
        self.assert_records("", self.tasks)

    def test_open_returns_only_open_records(self) -> None:
        self.assert_records("?status=open", [self.tasks[1], self.tasks[3]])

    def test_done_returns_only_done_records(self) -> None:
        self.assert_records("?status=done", [self.tasks[0], self.tasks[2]])

    def test_empty_storage_returns_empty_for_valid_requests(self) -> None:
        self.write_tasks([])
        for query in ("", "?status=open", "?status=done"):
            with self.subTest(query=query):
                self.assert_records(query, [])

    def test_missing_storage_returns_empty_for_valid_requests(self) -> None:
        self.data_file.unlink()
        for query in ("", "?status=open", "?status=done"):
            with self.subTest(query=query):
                self.assert_records(query, [])
        self.assertFalse(self.data_file.exists())

    def test_homogeneous_and_single_record_datasets(self) -> None:
        for stored_status in ("open", "done"):
            for count in (1, 3):
                records = [make_task(i, stored_status) for i in range(1, count + 1)]
                self.write_tasks(records)
                for requested_status in (None, "open", "done"):
                    with self.subTest(stored=stored_status, count=count, requested=requested_status):
                        query = "" if requested_status is None else "?status=" + requested_status
                        expected = records if requested_status in (None, stored_status) else []
                        self.assert_records(query, expected)

    def test_invalid_status_values_return_422_before_loading_storage(self) -> None:
        invalid_values = (
            "", "pending", "completed", "OPEN", "Done", " open", "open ",
            "open,done", "null", "None", "true", "false", "0", "1", "[]", "{}", "開く",
        )
        for value in invalid_values:
            with self.subTest(status=value), patch("app.service.load_tasks") as load:
                response = self.client.get("/tasks", params={"status": value})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertTrue(any(
                    error["loc"] == ["query", "status"]
                    for error in response.json()["detail"]
                ))
                load.assert_not_called()

    def test_bare_status_parameter_is_rejected(self) -> None:
        response = self.client.get("/tasks?status")
        self.assertEqual(response.status_code, 422)

    def test_percent_encoded_valid_status_is_accepted(self) -> None:
        self.assert_records("?status=%6Fpen", [self.tasks[1], self.tasks[3]])

    def test_duplicate_status_parameters_use_last_value(self) -> None:
        # FastAPI treats this as a scalar query parameter, not a list.
        for query, expected in (
            ("?status=open&status=done", [self.tasks[0], self.tasks[2]]),
            ("?status=done&status=open", [self.tasks[1], self.tasks[3]]),
            ("?status=invalid&status=open", [self.tasks[1], self.tasks[3]]),
        ):
            with self.subTest(query=query):
                self.assert_records(query, expected)

    def test_duplicate_status_with_invalid_last_value_is_rejected(self) -> None:
        for query in ("?status=open&status=invalid", "?status=done&status="):
            with self.subTest(query=query):
                self.assertEqual(self.client.get("/tasks" + query).status_code, 422)

    def test_status_filter_with_matching_search_text_in_either_parameter_order(self) -> None:
        # All fixtures match "launch"; q search correctness is a separate feature.
        for query, expected in (
            ("?status=open&q=launch", [self.tasks[1], self.tasks[3]]),
            ("?q=launch&status=done", [self.tasks[0], self.tasks[2]]),
        ):
            with self.subTest(query=query):
                self.assert_records(query, expected)

    def test_requests_do_not_modify_storage(self) -> None:
        original = self.data_file.read_bytes()
        for query in ("", "?status=open", "?status=done", "?status=invalid"):
            self.client.get("/tasks" + query)
        self.assertEqual(self.data_file.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
