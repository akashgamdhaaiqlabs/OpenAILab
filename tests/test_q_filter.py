"""Contract tests for q search through the service and HTTP API.

Search is a literal, case-insensitive substring of either title or description.
These tests protect search behavior without modifying repository task data.
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.service import list_tasks


class IsolatedSearchTestCase(unittest.TestCase):
    """Give each test its own data file with distinct matching/nonmatching tasks."""

    def setUp(self) -> None:
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.data_file = Path(temporary_directory.name) / "tasks.json"
        storage_patch = patch("app.store.DATA_FILE", self.data_file)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        records = (
            (9, "Launch checklist", "Coordinate customer rollout.", "open"),
            (4, "Fix redirect", "Resolve LAUNCH callback issue.", "done"),
            (7, "Plan workshop", "", "open"),
            (2, "Launch report", "Summarize launch results.", "done"),
            (6, "Release v1.2 [draft]", "Check C++ & Python + examples / 100%.", "open"),
            (8, "Café review", "Réviser le résumé.", "done"),
            (3, "Pack prelaunchkit", "Internal dry run.", "open"),
            (5, "Deployment notes", "Schedule the launch window.", "open"),
        )
        self.tasks = [
            {
                "id": task_id,
                "title": title,
                "description": description,
                "status": status,
                "priority": "medium",
                "created_at": "2026-01-01T00:00:00Z",
                "completed_at": "2026-01-02T00:00:00Z" if status == "done" else None,
            }
            for task_id, title, description, status in records
        ]
        self.write_tasks(self.tasks)

    def write_tasks(self, records: list[dict[str, Any]]) -> None:
        self.data_file.write_text(json.dumps(records), encoding="utf-8")


class SearchContract:
    """Run the same behavioral expectations through the service and HTTP API."""

    def assert_search(
        self, q: str | None, expected_ids: list[int], status: str | None = None
    ) -> None:
        actual = self.search(q=q, status=status)
        self.assertEqual([task["id"] for task in actual], expected_ids)
        expected = [next(task for task in self.tasks if task["id"] == task_id) for task_id in expected_ids]
        self.assertEqual(actual, expected, "Search must preserve complete task records")

    def test_omitted_q_preserves_all_records_and_order(self) -> None:
        self.assert_search(None, [9, 4, 7, 2, 6, 8, 3, 5])

    def test_omitted_q_preserves_status_filter(self) -> None:
        self.assert_search(None, [9, 7, 6, 3, 5], status="open")
        self.assert_search(None, [4, 2, 8], status="done")

    def test_title_only_match(self) -> None:
        self.assert_search("checklist", [9])

    def test_description_only_match(self) -> None:
        self.assert_search("callback", [4])

    def test_match_in_either_field_preserves_order_without_duplicates(self) -> None:
        # Task 2 matches both fields and must still appear just once.
        self.assert_search("launch", [9, 4, 2, 3, 5])

    def test_case_insensitive_matching_in_both_fields(self) -> None:
        for query in ("launch", "LAUNCH", "LaUnCh"):
            with self.subTest(q=query):
                self.assert_search(query, [9, 4, 2, 3, 5])

    def test_substring_at_start_middle_and_end_of_title(self) -> None:
        for query in ("Launch check", "eckl", "list"):
            with self.subTest(q=query):
                self.assert_search(query, [9])

    def test_substring_inside_a_larger_word(self) -> None:
        self.assert_search("prelaunch", [3])

    def test_substring_at_start_middle_and_end_of_description(self) -> None:
        for query in ("Coordinate", "customer", "rollout."):
            with self.subTest(q=query):
                self.assert_search(query, [9])

    def test_multiword_phrase(self) -> None:
        self.assert_search("launch window", [5])

    def test_query_does_not_match_across_field_boundaries(self) -> None:
        self.assert_search("checklist Coordinate", [])

    def test_empty_description_does_not_prevent_title_match(self) -> None:
        self.assert_search("workshop", [7])

    def test_unmatched_query_returns_empty(self) -> None:
        self.assert_search("zzzz_no_match_8472", [])

    def test_status_priority_and_timestamps_are_not_searched(self) -> None:
        for query in ("open", "done", "medium", "2026-01-01"):
            with self.subTest(q=query):
                self.assert_search(query, [])

    def test_query_longer_than_any_field_returns_empty(self) -> None:
        self.assert_search("x" * 500, [])

    def test_literal_punctuation_and_url_sensitive_characters(self) -> None:
        for query in ("[draft]", "C++", "&", "+", "/", "100%"):
            with self.subTest(q=query):
                self.assert_search(query, [6])

    def test_regex_metacharacters_are_literal(self) -> None:
        self.assert_search(".*", [])

    def test_accented_title_is_case_insensitive(self) -> None:
        self.assert_search("CAFÉ", [8])

    def test_accented_description_is_case_insensitive(self) -> None:
        self.assert_search("RÉSUMÉ", [8])

    def test_whitespace_only_query_is_literal_and_does_not_match(self) -> None:
        # The API accepts nonempty strings; the spec does not require trimming.
        self.assert_search("    ", [])

    def test_q_and_open_status_are_intersected(self) -> None:
        self.assert_search("launch", [9, 3, 5], status="open")

    def test_q_and_done_status_are_intersected(self) -> None:
        self.assert_search("launch", [4, 2], status="done")

    def test_match_excluded_by_status_returns_empty(self) -> None:
        self.assert_search("résumé", [], status="open")

    def test_no_search_match_with_valid_status_returns_empty(self) -> None:
        self.assert_search("zzzz_no_match_8472", [], status="done")

    def test_empty_storage_returns_empty(self) -> None:
        self.write_tasks([])
        for status in (None, "open", "done"):
            with self.subTest(status=status):
                self.assert_search("launch", [], status=status)

    def test_missing_storage_returns_empty_without_creating_file(self) -> None:
        self.data_file.unlink()
        self.assert_search("launch", [])
        self.assertFalse(self.data_file.exists())

    def test_single_matching_record_is_returned(self) -> None:
        self.write_tasks([self.tasks[0]])
        self.assert_search("launch", [9])

    def test_single_nonmatching_record_is_excluded(self) -> None:
        self.write_tasks([self.tasks[2]])
        self.assert_search("launch", [])

    def test_all_matching_records_are_returned(self) -> None:
        self.write_tasks([self.tasks[0], self.tasks[1], self.tasks[3]])
        self.assert_search("launch", [9, 4, 2])

    def test_search_does_not_modify_storage(self) -> None:
        original = self.data_file.read_bytes()
        for query in ("launch", "LAUNCH", "zzzz_no_match_8472"):
            self.search(q=query)
        self.assertEqual(self.data_file.read_bytes(), original)

    def test_successive_searches_do_not_leak_state(self) -> None:
        self.assert_search("checklist", [9])
        self.assert_search("résumé", [8])
        self.assert_search(None, [9, 4, 7, 2, 6, 8, 3, 5])


class QFilterServiceTests(SearchContract, IsolatedSearchTestCase):
    def search(self, q: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        return list_tasks(status=status, q=q)


class QFilterApiTests(SearchContract, IsolatedSearchTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = self.enterContext(TestClient(app))

    def search(self, q: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        params = {}
        if q is not None:
            params["q"] = q
        if status is not None:
            params["status"] = status
        response = self.client.get("/tasks", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_empty_and_bare_q_are_rejected_before_loading_storage(self) -> None:
        for query in ("?q=", "?q"):
            with self.subTest(query=query), patch("app.service.load_tasks") as load:
                response = self.client.get("/tasks" + query)
                self.assertEqual(response.status_code, 422)
                self.assertTrue(any(
                    error["loc"] == ["query", "q"]
                    for error in response.json()["detail"]
                ))
                load.assert_not_called()

    def test_invalid_status_is_rejected_even_with_valid_q(self) -> None:
        response = self.client.get("/tasks?q=launch&status=invalid")
        self.assertEqual(response.status_code, 422)
        self.assertTrue(any(
            error["loc"] == ["query", "status"]
            for error in response.json()["detail"]
        ))

    def test_duplicate_q_uses_last_value(self) -> None:
        response = self.client.get("/tasks?q=launch&q=workshop")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([task["id"] for task in response.json()], [7])

    def test_duplicate_q_with_empty_last_value_is_rejected(self) -> None:
        self.assertEqual(self.client.get("/tasks?q=launch&q=").status_code, 422)

    def test_parameter_order_does_not_change_intersection(self) -> None:
        for query in ("?status=open&q=launch", "?q=launch&status=open"):
            with self.subTest(query=query):
                response = self.client.get("/tasks" + query)
                self.assertEqual(response.status_code, 200)
                self.assertEqual([task["id"] for task in response.json()], [9, 3, 5])

    def test_percent_encoded_query_is_decoded_before_matching(self) -> None:
        response = self.client.get("/tasks?q=launch%20window")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([task["id"] for task in response.json()], [5])


if __name__ == "__main__":
    unittest.main()
