"""Completion regression tests exercising real JSON persistence with isolated data."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import Task
from app.service import complete_task, get_task
from app.store import load_tasks


class IsolatedCompletionTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data_file = Path(directory.name) / "tasks.json"
        storage_patch = patch("app.store.DATA_FILE", self.data_file)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        self.tasks = [
            {
                "id": task_id,
                "title": title,
                "description": "" if task_id == 7 else "Preserve this description",
                "status": status,
                "priority": "low" if task_id == 7 else "high",
                "created_at": "2026-01-01T00:00:00Z",
                "completed_at": "2026-01-02T00:00:00Z" if status == "done" else None,
            }
            for task_id, title, status in (
                (9, "Archive report", "done"),
                (4, "Launch checklist", "open"),
                (7, "Réviser le résumé", "open"),
                (2, "Ship update", "open"),
            )
        ]
        self.write_tasks(self.tasks)

    def write_tasks(self, tasks: list[dict[str, Any]]) -> None:
        self.data_file.write_text(json.dumps(tasks), encoding="utf-8")

    def read_records(self) -> list[dict[str, Any]]:
        # Read the file independently of the service's returned task.
        return json.loads(self.data_file.read_text(encoding="utf-8"))


class CompletionServiceTests(IsolatedCompletionTestCase):
    def test_completion_persists_and_matches_a_fresh_service_read(self) -> None:
        returned = complete_task(4)
        self.assertEqual(returned["status"], "done")
        self.assertEqual(get_task(4), returned)
        self.assertEqual(self.read_records()[1], returned)

    def test_completion_persists_a_recent_timezone_aware_utc_timestamp(self) -> None:
        before = datetime.now(timezone.utc)
        returned = complete_task(4)
        after = datetime.now(timezone.utc)
        timestamp = datetime.fromisoformat(returned["completed_at"])
        self.assertEqual(timestamp.utcoffset(), timedelta(0))
        self.assertLessEqual(before, timestamp)
        self.assertLessEqual(timestamp, after)
        self.assertEqual(self.read_records()[1]["completed_at"], returned["completed_at"])

    def test_only_status_and_completed_at_change_and_record_order_is_preserved(self) -> None:
        returned = complete_task(4)
        expected = deepcopy(self.tasks)
        expected[1]["status"] = "done"
        expected[1]["completed_at"] = returned["completed_at"]
        self.assertEqual(self.read_records(), expected)

    def test_first_middle_and_last_records_can_be_completed(self) -> None:
        for index in (0, 1, 3):
            with self.subTest(index=index):
                self.write_tasks(self.tasks)
                returned = complete_task(self.tasks[index]["id"])
                persisted = self.read_records()
                self.assertEqual(persisted[index], returned)
                self.assertEqual(persisted[index]["status"], "done")
                self.assertIsNotNone(persisted[index]["completed_at"])

    def test_single_task_is_persisted_without_changing_its_identity(self) -> None:
        self.write_tasks([self.tasks[1]])
        returned = complete_task(4)
        self.assertEqual(self.read_records(), [returned])
        self.assertEqual(returned["id"], 4)

    def test_empty_description_unicode_title_and_priority_are_preserved(self) -> None:
        returned = complete_task(7)
        self.assertEqual(returned["title"], "Réviser le résumé")
        self.assertEqual(returned["description"], "")
        self.assertEqual(returned["priority"], "low")
        self.assertEqual(self.read_records()[2], returned)

    def test_unknown_ids_return_none_without_writing(self) -> None:
        original = self.data_file.read_bytes()
        with patch("app.service.save_tasks") as save:
            for task_id in (-1, 0, 999):
                with self.subTest(task_id=task_id):
                    self.assertIsNone(complete_task(task_id))
            save.assert_not_called()
        self.assertEqual(self.data_file.read_bytes(), original)

    def test_empty_storage_returns_none_without_writing(self) -> None:
        self.write_tasks([])
        original = self.data_file.read_bytes()
        self.assertIsNone(complete_task(4))
        self.assertEqual(self.data_file.read_bytes(), original)

    def test_missing_storage_returns_none_without_creating_a_file(self) -> None:
        self.data_file.unlink()
        self.assertIsNone(complete_task(4))
        self.assertFalse(self.data_file.exists())

    def test_storage_write_failure_is_propagated_instead_of_returning_success(self) -> None:
        original = self.data_file.read_bytes()
        with patch("app.service.save_tasks", side_effect=PermissionError("Read-only storage")):
            with self.assertRaises(PermissionError):
                complete_task(4)
        self.assertEqual(self.data_file.read_bytes(), original)


class CompletionApiTests(IsolatedCompletionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = self.enterContext(TestClient(app))

    def complete(self, task_id: int) -> dict[str, Any]:
        response = self.client.post(f"/tasks/{task_id}/complete")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_post_response_matches_followup_get_and_disk_record(self) -> None:
        returned = self.complete(4)
        self.assertEqual(returned["status"], "done")
        self.assertIsNotNone(returned["completed_at"])
        response = self.client.get("/tasks/4")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), returned)
        stored = Task.model_validate(self.read_records()[1]).model_dump(mode="json")
        self.assertEqual(stored, returned)

    def test_completion_survives_a_new_client_session(self) -> None:
        returned = self.complete(4)
        with TestClient(app) as new_client:
            response = new_client.get("/tasks/4")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), returned)

    def test_completed_task_leaves_open_filter_and_enters_done_filter(self) -> None:
        self.complete(4)
        for status, expected in (("open", [7, 2]), ("done", [9, 4])):
            with self.subTest(status=status):
                response = self.client.get("/tasks", params={"status": status})
                self.assertEqual(response.status_code, 200)
                self.assertEqual([task["id"] for task in response.json()], expected)

    def test_completion_is_visible_in_combined_status_and_search_filters(self) -> None:
        self.complete(4)
        for status, expected in (("open", []), ("done", [4])):
            with self.subTest(status=status):
                response = self.client.get("/tasks", params={"status": status, "q": "LAUNCH"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual([task["id"] for task in response.json()], expected)

    def test_completing_multiple_tasks_persists_both_changes(self) -> None:
        self.complete(4)
        self.complete(7)
        self.assertEqual([task["status"] for task in self.read_records()], ["done", "done", "done", "open"])

    def test_repeated_completion_remains_done_and_matches_saved_response(self) -> None:
        self.complete(4)
        returned = self.complete(4)
        self.assertEqual(self.client.get("/tasks/4").json(), returned)
        self.assertEqual(self.read_records()[1]["status"], "done")
        self.assertEqual(len(self.read_records()), len(self.tasks))

    def test_already_done_task_returns_success_without_losing_other_fields(self) -> None:
        returned = self.complete(9)
        self.assertEqual(returned["status"], "done")
        for field in ("id", "title", "description", "priority", "created_at"):
            self.assertEqual(returned[field], self.tasks[0][field])
        self.assertEqual(self.client.get("/tasks/9").json(), returned)

    def test_unknown_ids_return_404_without_modifying_storage(self) -> None:
        original = self.data_file.read_bytes()
        for task_id in (-1, 0, 999):
            with self.subTest(task_id=task_id):
                response = self.client.post(f"/tasks/{task_id}/complete")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json(), {"detail": "Task not found"})
        self.assertEqual(self.data_file.read_bytes(), original)

    def test_invalid_id_formats_return_422_before_loading_storage(self) -> None:
        for task_id in ("abc", "1.5", "true"):
            with self.subTest(task_id=task_id), patch("app.service.load_tasks") as load:
                response = self.client.post(f"/tasks/{task_id}/complete")
                self.assertEqual(response.status_code, 422)
                self.assertTrue(any(
                    error["loc"] == ["path", "task_id"]
                    for error in response.json()["detail"]
                ))
                load.assert_not_called()

    def test_empty_storage_returns_404_without_adding_records(self) -> None:
        self.write_tasks([])
        self.assertEqual(self.client.post("/tasks/4/complete").status_code, 404)
        self.assertEqual(self.read_records(), [])

    def test_missing_storage_returns_404_without_creating_a_file(self) -> None:
        self.data_file.unlink()
        self.assertEqual(self.client.post("/tasks/4/complete").status_code, 404)
        self.assertFalse(self.data_file.exists())

    def test_get_on_completion_endpoint_is_rejected_without_modifying_storage(self) -> None:
        original = self.data_file.read_bytes()
        self.assertEqual(self.client.get("/tasks/4/complete").status_code, 405)
        self.assertEqual(self.data_file.read_bytes(), original)

    def test_write_failure_returns_500_instead_of_false_success(self) -> None:
        original = self.data_file.read_bytes()
        with patch("app.service.save_tasks", side_effect=PermissionError("Read-only storage")):
            with TestClient(app, raise_server_exceptions=False) as client:
                response = client.post("/tasks/4/complete")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.data_file.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
