"""servers/NAME/tools.json "ask_tools" ({tool: reason}): the tools sandbox-ai's MCP gateway asks about before each call
by default (sandbox-ai's scripts/catalog_tools.py takes them into its snapshot, sandbox/mcp_catalog_tools.json "asks";
security review 2026-12-21 G-03). Without them here the snapshot's next regeneration dropped the questions, and the
tools that run the agent's code ran unasked again (weekly bug-class review 2026-12-27, R1-C).

A tool whose name says it runs code or commands is asked, or named in NOT_ASKED with the reason it is not.
unittest, not pytest: CI runs `python3 -m unittest discover -s tests` without pytest installed."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS_CODE = re.compile(r"(?i)(^|_)(evaluate|eval|run_?code|run_command|exec|execute|start_job|run_tests|run_script|"
                       r"script|shell|command)(_|$)|^run$|ExecuteDebuggerCommand|EvalExpression")
ASKED = {"playwright": {"browser_run_code_unsafe", "browser_evaluate"}, "chrome-devtools": {"evaluate_script"},
         "exec": {"run_command", "run_tests", "start_job"}}
NOT_ASKED = {
    ("dbhub", "execute_sql"): "SQL against the database you gave it, its account's rights (read-only by default)",
    ("duckdb", "execute_query"): "SQL in the server's own container, over the files you mounted",
    ("frida", "run_script"): "the server's purpose: the agent's script in the target process you released",
    ("x64dbg", "EvalExpression"): "x64dbg's own signed rules: every tool unasked, the results untrusted",
    ("x64dbg", "ExecuteDebuggerCommand"): "x64dbg's own signed rules: every tool unasked, the results untrusted",
    ("x64dbg", "run"): "x64dbg's own signed rules: every tool unasked, the results untrusted",
}


def records():
    for path in sorted((ROOT / "servers").glob("*/tools.json")):
        yield path.parent.name, json.loads(path.read_text(encoding="utf-8"))


class AskTools(unittest.TestCase):
    def test_each_ask_names_a_tool_of_the_server_with_a_short_reason(self):
        for name, record in records():
            asked = record.get("ask_tools", {})
            with self.subTest(server=name):
                self.assertIsInstance(asked, dict)
                for tool, reason in asked.items():
                    self.assertIn(tool, record["tools"])
                    self.assertTrue(isinstance(reason, str) and 0 < len(reason) <= 200, (tool, reason))

    def test_the_tools_that_run_the_agents_code_are_asked(self):
        for name, wanted in ASKED.items():
            with self.subTest(server=name):
                record = json.loads((ROOT / "servers" / name / "tools.json").read_text(encoding="utf-8"))
                self.assertLessEqual(wanted, set(record.get("ask_tools", {})))

    def test_a_tool_named_as_running_code_is_asked_or_said_why_not(self):
        for name, record in records():
            for tool in record.get("tools", []):
                if RUNS_CODE.search(tool):
                    with self.subTest(server=name, tool=tool):
                        self.assertTrue(tool in record.get("ask_tools", {}) or (name, tool) in NOT_ASKED,
                                        f"servers/{name}: {tool} runs code or commands: add it to its tools.json "
                                        "\"ask_tools\" with the reason, or to NOT_ASKED here with why not")


if __name__ == "__main__":
    unittest.main()
