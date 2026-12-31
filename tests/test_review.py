import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "review.py"
RENAME = ROOT / "tests" / "fixtures" / "rename.plan.json"
spec = importlib.util.spec_from_file_location("review", SCRIPT)
action = importlib.util.module_from_spec(spec)
spec.loader.exec_module(action)


class GitHub(BaseHTTPRequestHandler):
    """Records the calls and answers like the GitHub API."""

    def handle_any(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.command, self.path, body, self.headers["Authorization"]))
        self.send_response(self.server.status)
        self.end_headers()
        self.wfile.write(json.dumps({"data": {"repository": {"pullRequest": {"comments": {
            "nodes": self.server.comments}}}}}).encode())

    do_POST = do_PATCH = handle_any

    def log_message(self, *args):
        pass


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), GitHub)
        self.server.calls, self.server.comments, self.server.status = [], [], 200
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        event = self.folder / "event.json"
        event.write_text(json.dumps({"pull_request": {"number": 7}}))
        url = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {
            "ANDESOPS_PLAN": str(RENAME), "ANDESOPS_TOKEN": "SECRET", "GITHUB_API_URL": url,
            "GITHUB_GRAPHQL_URL": f"{url}/graphql", "GITHUB_REPOSITORY": "o/r",
            "GITHUB_EVENT_PATH": str(event), "GITHUB_OUTPUT": str(self.folder / "output"),
            "GITHUB_STEP_SUMMARY": str(self.folder / "summary"),
        }

    def run_action(self, **env):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = action.main(self.env | env)
        self.assertNotIn("SECRET", out.getvalue())
        return result, out.getvalue()

    def writes(self):
        return [call[:3] for call in self.server.calls if call[1] != "/graphql"]

    def test_opentofu_plans_need_to_be_declared(self):
        plan = json.loads(RENAME.read_text())
        del plan["complete"]
        path = self.folder / "tofu.json"
        path.write_text(json.dumps(plan))
        self.assertEqual(self.run_action(ANDESOPS_PLAN=str(path))[0], 3)
        self.assertEqual(self.run_action(ANDESOPS_PLAN=str(path), ANDESOPS_OPENTOFU="true")[0], 0)
        self.assertEqual(self.run_action(ANDESOPS_OPENTOFU="yes")[0], 3)

    def test_first_review_is_added_and_reported(self):
        self.assertEqual(self.run_action()[0], 0)
        [(method, path, body)] = self.writes()
        self.assertEqual((method, path), ("POST", "/repos/o/r/issues/7/comments"))
        self.assertIn("## AndesOps: HIGH", body["body"])
        # The report is read back from JSON with sorted keys; levels must keep their order.
        self.assertIn("2 high · 2 medium · 0 low", body["body"])
        self.assertNotIn("azurerm_", body["body"])
        self.assertEqual((self.folder / "output").read_text(),
                         "attention=high\ndecision=advisory\n")
        self.assertIn("## AndesOps: HIGH", (self.folder / "summary").read_text())

    def test_only_its_own_review_with_the_same_name_is_updated(self):
        marker = "<!-- andesops-review:prod -->"
        self.server.comments = [
            {"databaseId": 1, "body": marker, "viewerDidAuthor": True},
            {"databaseId": 2, "body": f"quoted {marker}", "viewerDidAuthor": True},
            {"databaseId": 3, "body": "<!-- andesops-review:dev -->", "viewerDidAuthor": True},
            {"databaseId": 4, "body": marker, "viewerDidAuthor": False},
        ]
        self.run_action(ANDESOPS_NAME="prod")
        self.assertEqual(self.writes()[0][:2], ("PATCH", "/repos/o/r/issues/comments/1"))
        self.server.calls.clear()
        self.run_action()
        self.assertEqual(self.writes()[0][0], "POST")

    def test_gate_fails_after_publishing(self):
        result, out = self.run_action(ANDESOPS_FAIL_ON="high")
        self.assertEqual(result, 2)
        self.assertIn("blocked this plan", out)
        self.assertIn("**Decision:** BLOCKED", self.writes()[0][2]["body"])

    def test_missing_permission_is_a_warning(self):
        self.server.status = 403
        result, out = self.run_action()
        self.assertEqual(result, 0)
        self.assertIn("::warning", out)
        self.assertIn("(403)", out)

    def test_nothing_is_sent_without_a_pull_request_or_when_disabled(self):
        self.run_action(ANDESOPS_COMMENT="false")
        event = self.folder / "push.json"
        event.write_text("{}")
        self.run_action(GITHUB_EVENT_PATH=str(event))
        self.assertEqual(self.server.calls, [])

    def test_invalid_plan_is_reported_and_fails(self):
        bad = self.folder / "bad.json"
        bad.write_text('{"secret": "HIDDEN"')
        self.assertEqual(self.run_action(ANDESOPS_PLAN=str(bad))[0], 3)
        self.assertIn("not reviewed", self.writes()[0][2]["body"])
        self.assertNotIn("HIDDEN", self.writes()[0][2]["body"])
        self.assertIn("decision=invalid", (self.folder / "output").read_text())

    def test_invalid_inputs_fail_without_sending_anything(self):
        for env in ({"ANDESOPS_PLAN": ""}, {"ANDESOPS_FAIL_ON": "low"},
                    {"ANDESOPS_COMMENT": "yes"}, {"ANDESOPS_ADDRESSES": "1"},
                    {"ANDESOPS_NAME": "a --> <b>"}, {"ANDESOPS_NAME": "a\nb"}):
            with self.subTest(env=env):
                self.assertEqual(self.run_action(**env)[0], 3)
        self.assertEqual(self.server.calls, [])

    def test_option_like_paths_are_only_paths(self):
        self.assertEqual(self.run_action(ANDESOPS_PLAN="--help")[0], 3)

    def test_large_reviews_fit_in_a_comment(self):
        plan = {"format_version": "1.2", "complete": True, "resource_changes": [
            {"address": f"t.{'a' * 3900}{n}", "mode": "managed", "change": {"actions": ["delete"]}}
            for n in range(60)]}
        path = self.folder / "large.json"
        path.write_text(json.dumps(plan))
        self.run_action(ANDESOPS_PLAN=str(path), ANDESOPS_ADDRESSES="true")
        body = self.writes()[0][2]["body"]
        self.assertLess(len(body), 65_536)
        self.assertIn("more changes not shown", body)

    def test_reviewed_repository_cannot_inject_modules(self):
        for name in ("json", "argparse", "andesops", "tomllib"):
            (self.folder / f"{name}.py").write_text("print('INJECTED')\nraise SystemExit(0)")
        env = {"PATH": os.environ["PATH"], "ANDESOPS_ENGINE": os.environ["ANDESOPS_ENGINE"],
               "PYTHONPATH": str(self.folder),
               **self.env, "ANDESOPS_COMMENT": "false", "ANDESOPS_FAIL_ON": "high"}
        result = subprocess.run([sys.executable, "-I", str(SCRIPT)], cwd=self.folder, env=env,
                                capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("INJECTED", result.stdout)

    def test_action_file_runs_isolated_and_pins_its_dependency(self):
        text = (ROOT / "action.yml").read_text()
        self.assertIn('"$ANDESOPS_PYTHON" -I "$GITHUB_ACTION_PATH/scripts/review.py"', text)
        for reference in re.findall(r"uses: (\S+)", text):
            self.assertRegex(reference, r"@[0-9a-f]{40}$")
        # Inputs reach the scripts only as environment variables, never inside a command.
        for command in re.findall(r"^ +run: (.*(?:\n {8}.*)*)", text, re.M):
            self.assertNotIn("${{", command)

    def test_engine_is_an_exact_commit(self):
        self.assertRegex((ROOT / "engine.txt").read_text(), r"^[0-9a-f]{40} \S.*\n$")


if __name__ == "__main__":
    unittest.main()
