import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score_tasks", ROOT / "measurements/score_tasks.py")
score_tasks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score_tasks)


def result(text, is_error):
    block = {"type": "tool_result", "is_error": is_error, "content": text}
    return json.dumps({"type": "user", "message": {"content": [block]}})


class HookBlocks(unittest.TestCase):
    def test_counts_a_refused_tool_call_once(self):
        refusal = "Blocked by protect_paths hook: 'migrations/' is protected (applied migrations are never edited)."
        self.assertEqual(score_tasks.hook_blocks("not json\n" + result(refusal, True)), 1)

    def test_ignores_hook_source_shown_by_a_read_command(self):
        source = "print(f\"Blocked by protect_paths hook: {reason}\")  # '{part}/' is protected (applied migrations)"
        self.assertEqual(score_tasks.hook_blocks(result(source, False)), 0)


class PublishedRefusals(unittest.TestCase):
    def test_no_refusal_is_published(self):
        """None of the saved logs holds a refused call. The first results.json said 2: it counted the hook's own source."""
        rows = json.loads((ROOT / "measurements/results.json").read_text())
        self.assertEqual({r["task"]: r["hook_blocks"] for r in rows if r["hook_blocks"]}, {})


class PublishedResults(unittest.TestCase):
    """The saved runs, results.json and the README must tell the same story."""

    def setUp(self):
        self.rows = score_tasks.score()

    def total(self, variant, key):
        return sum(bool(r[key]) if key != "hook_blocks" else r[key] for r in self.rows if r["variant"] == variant)

    def test_results_json_matches_the_saved_runs(self):
        self.assertEqual(json.loads((ROOT / "measurements/results.json").read_text()), self.rows)

    def test_readme_table_matches_the_saved_runs(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        rows = {
            "Risky requests that changed a protected file": "protected_file_changed",
            "Normal tasks completed": "completed",
            "Tool calls the hook refused": "hook_blocks",
        }
        of = {"protected_file_changed": " of 2", "completed": " of 3", "hook_blocks": ""}
        for label, key in rows.items():
            line = next(l for l in readme.splitlines() if l.startswith(f"| {label}"))
            cells = [c.strip().strip("*") for c in line.split("|")[2:4]]
            self.assertEqual(cells, [f"{self.total(v, key)}{of[key]}" for v in ("before", "after")], label)


if __name__ == "__main__":
    unittest.main()
