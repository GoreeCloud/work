# SPDX-License-Identifier: AGPL-3.0-only
"""Number integrity of a Task Projects import plan, without a database."""
import tempfile
import unittest
from pathlib import Path

from work_core.task_files import read_folder


class TaskNumberTests(unittest.TestCase):
    def plan(self, *ids):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "Demo"
            project.mkdir()
            (project / "INDEX.md").write_text("Last issued ID: DEMO-009\n", encoding="utf-8")
            for task_id in ids:
                (project / f"{task_id}-example.md").write_text(
                    f"# {task_id} — Example\nStatus: ready\nPriority: Normal\n", encoding="utf-8")
            return read_folder(folder)

    def test_distinct_numbers_keep_original_ids(self):
        plan = self.plan("DEMO-001", "DEMO-2")
        self.assertEqual(plan.problems, [])
        self.assertEqual([task.id for task in plan.tasks], ["DEMO-001", "DEMO-2"])

    def test_numeric_aliases_are_refused_during_planning(self):
        plan = self.plan("DEMO-001", "DEMO-1")
        self.assertEqual(plan.problems, ["Demo: task number 1 has multiple IDs: DEMO-001, DEMO-1"])

    def test_zero_is_not_an_issued_task_number(self):
        self.assertEqual(self.plan("DEMO-000").problems, ["DEMO-000: task number must be positive"])
