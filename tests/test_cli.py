from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from triggerdiff.cli import main
from triggerdiff.snapshot import Repository


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def run_report(self, *flags):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = main(["--repo", str(ROOT), "--before", "dir:examples/before",
                         "--after", "dir:examples/after", "--cases", "examples/cases.toml", *flags])
        return code, stream.getvalue()

    def test_demo_snapshot_and_exit_codes(self):
        code, output = self.run_report()
        self.assertEqual(code, 0)
        self.assertIn("2 changed / 5 decisions", output)
        self.assertIn("paths[2]", output)
        self.assertEqual(self.run_report("--fail-on-change")[0], 1)
        code, output = self.run_report("--json")
        rows = json.loads(output)["decisions"]
        self.assertEqual(code, 0)
        self.assertEqual([r["after"]["state"] for r in rows], ["runs", "skipped", "runs", "skipped", "runs"])
        self.assertIn("paths[3]", rows[2]["after"]["reason"])

    def test_expectation_checks_candidate_even_when_both_versions_skip(self):
        options = ("--cases", "examples/expectations.toml")
        bad = "dir:examples/after"
        good = "dir:examples/before"
        code, output = self.run_report(*options, "--before", bad, "--after", bad)
        self.assertEqual(code, 1)
        self.assertIn("skipped -> skipped", output)
        self.assertIn("expect  runs (failed)", output)
        self.assertIn("0 changed / 1 decisions", output)
        self.assertIn("1 failed / 1 expectations", output)
        code, output = self.run_report(*options, "--before", bad, "--after", good, "--json")
        self.assertEqual(code, 0)
        row, = json.loads(output)["decisions"]
        self.assertEqual((row["before"]["state"], row["after"]["state"], row["expected"]),
                         ("skipped", "runs", "runs"))

    def test_markdown_shows_changes_and_failed_expectations_with_original_exit_code(self):
        code, report = self.run_report("--markdown", "--fail-on-change")
        self.assertEqual(code, 1)
        self.assertIn("| Scenario | Workflow | Before | After | Expectation |", report)
        self.assertIn("Docs-only PR", report)
        self.assertNotIn("Release tag", report)
        code, report = self.run_report("--markdown", "--all")
        self.assertEqual(code, 0)
        self.assertIn("Release tag", report)
        bad = "dir:examples/after"
        code, report = self.run_report("--markdown", "--cases", "examples/expectations.toml",
                                       "--before", bad, "--after", bad)
        self.assertEqual(code, 1)
        self.assertIn("`runs` (failed)", report)
        self.assertIn("0 changed / 1 decisions", report)

    def test_markdown_renders_scenario_input_as_literal_table_text(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            (path / "ci.yml").write_text("on: push\n", encoding="utf-8")
            (path / "cases.toml").write_text(
                '[[case]]\nname = "left | right\\n<tag> [link](https://example.com)"\n'
                'event = "push"\nbranch = "main"\npaths = []\n', encoding="utf-8")
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["--repo", root, "--before", "dir:.", "--after", "dir:.",
                                       "--cases", "cases.toml", "--markdown", "--all"]), 0)
            rows = output.getvalue().splitlines()
            row, = [line for line in rows if line.startswith("| left")]
            self.assertIn("left &#124; right &#60;tag&#62;", row)
            self.assertNotIn("[link](", row)
            self.assertEqual(row.count("|"), 6)

    def test_expectation_distinguishes_missing_invalid_and_skipped_workflows(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            case = path / "cases.toml"
            workflow = path / "ci.yml"
            args = ["--repo", root, "--before", "dir:.", "--after", "dir:.", "--cases", case.name, "--json"]
            for state, expected_exit in (("runs", 1), ("absent", 0), ("unknown", 2)):
                case.write_text('[[case]]\nname = "push"\nevent = "push"\nbranch = "main"\n'
                                f'paths = []\nexpect = {{ "ci.yml" = "{state}" }}\n', encoding="utf-8")
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(main(args), expected_exit)
            case.write_text('[[case]]\nname = "push"\nevent = "push"\nbranch = "main"\n'
                            'paths = []\nexpect = { "ci.yml" = "skipped" }\n', encoding="utf-8")
            workflow.write_text("on: [push,", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 2)
            workflow.write_text("on: pull_request\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)

    def test_case_input_errors(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            (path / "ci.yml").write_text("on: push\n", encoding="utf-8")
            for case in ('case = ["oops"]', '[[case]]\nname = "x"\nevent = "push"\nbranch = "main"'):
                (path / "cases.toml").write_text(case, encoding="utf-8")
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main(["--repo", root, "--before", "dir:.", "--after", "dir:.",
                                           "--cases", "cases.toml"]), 2)

    def test_git_history_and_worktree(self):
        with TemporaryDirectory() as root:
            path = Path(root)

            def git(*args):
                return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True,
                                      text=True).stdout.strip()

            git("init", "-b", "main")
            git("config", "user.name", "Triggerdiff test")
            git("config", "user.email", "test@example.invalid")
            workflow = path / ".github" / "workflows" / "ci.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("on: push\n", encoding="utf-8")
            renamed = path / "old name.txt"
            renamed.write_text("content", encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "base")
            git("checkout", "-b", "topic")
            git("mv", "old name.txt", "new name.txt")
            git("commit", "-m", "rename")
            git("checkout", "main")
            (path / "only-main.txt").touch()
            git("add", ".")
            git("commit", "-m", "main branch moved")
            workflow.write_text("on: pull_request\n", encoding="utf-8")
            repo = Repository(path)
            self.assertEqual(set(repo.changed("pull_request", "main", "topic")), {"old name.txt", "new name.txt"})
            self.assertEqual(set(repo.changed("push", "main", "topic")),
                             {"old name.txt", "new name.txt", "only-main.txt"})
            self.assertEqual(set(repo.workflows("main")), {"ci.yml"})
            self.assertIn(b"on: push", repo.workflows("main")["ci.yml"])
            self.assertIn(b"on: pull_request", repo.workflows("worktree")["ci.yml"])
            cases = path / ".triggerdiff.toml"
            cases.write_text('[[case]]\nname = "pr"\nevent = "pull_request"\nbranch = "main"\n'
                             'base = "main"\nhead = "topic"\n', encoding="utf-8")
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(["--repo", root, "--fail-on-change"]), 1)
            self.assertIn("skipped -> runs", stream.getvalue())

    def test_pr_event_uses_merge_base_target_branch_activity_and_head(self):
        with TemporaryDirectory() as root:
            path = Path(root)

            def git(*args):
                return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True,
                                      text=True).stdout.strip()

            git("init", "-b", "releases/2026/december")
            git("config", "user.name", "Triggerdiff test")
            git("config", "user.email", "test@example.invalid")
            workflow = path / ".github" / "workflows" / "ci.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("on:\n  pull_request:\n    types: [synchronize]\n"
                                "    branches: ['releases/**']\n    paths: ['docs/**']\n"
                                "  push:\n    branches: ['releases/**']\n"
                                "    paths: ['docs/base-only.md']\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "common ancestor")
            git("checkout", "-b", "topic")
            (path / "docs").mkdir()
            (path / "docs" / "install.md").touch()
            git("add", "docs")
            git("commit", "-m", "edit documentation")
            head = git("rev-parse", "HEAD")
            git("checkout", "releases/2026/december")
            # This change exists only on the base branch. A two-dot diff would include it.
            (path / "docs").mkdir()
            (path / "docs" / "base-only.md").touch()
            git("add", "docs")
            git("commit", "-m", "advance target branch")
            base = git("rev-parse", "HEAD")

            # Prove that a dirty worktree is never used as the default PR head.
            workflow.write_text("on: push\n", encoding="utf-8")
            event = path / "event.json"
            payload = {"number": 12, "action": "synchronize", "pull_request": {
                "base": {"sha": base, "ref": "releases/2026/december"},
                "head": {"sha": head, "ref": "topic"},
            }}
            event.write_text(json.dumps(payload), encoding="utf-8-sig")
            args = ["--repo", root, "--pr-event", event.name, "--json"]
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(args), 0)
            row, = json.loads(stream.getvalue())["decisions"]
            self.assertEqual(row["case"], "PR #12")
            self.assertEqual((row["before"]["state"], row["after"]["state"]), ("runs", "runs"))
            self.assertIn("docs/install.md", row["after"]["reason"])
            self.assertNotIn("base-only", row["after"]["reason"])
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(args + ["--after", "worktree", "--fail-on-change"]), 1)
            row, = json.loads(stream.getvalue())["decisions"]
            self.assertEqual(row["after"]["state"], "skipped")

            # Both snapshots can already skip the required workflow.
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(args + ["--before", "worktree", "--after", "worktree",
                                              "--expect", "ci.yml=runs", "--expect", "legacy.yml=absent"]), 1)
            ci, legacy = json.loads(stream.getvalue())["decisions"]
            self.assertEqual((ci["before"]["state"], ci["after"]["state"], ci["expected"]),
                             ("skipped", "skipped", "runs"))
            self.assertEqual((legacy["after"]["state"], legacy["expected"]), ("absent", "absent"))

            for sha, message in (("HEAD", "full Git commit hashes"), ("0" * 40, "fetch-depth: 0")):
                payload["pull_request"]["head"]["sha"] = sha
                event.write_text(json.dumps(payload), encoding="utf-8")
                with redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(main(args), 2)
                self.assertIn(message, errors.getvalue())

            # A push carries both endpoints and must include the deletion of the base-only file.
            push = {"ref": "refs/heads/releases/2026/december", "before": base, "after": head, "forced": True}
            event.write_text(json.dumps(push), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(["--repo", root, "--push-event", event.name, "--json",
                                       "--expect", "ci.yml=runs"]), 0)
            row, = json.loads(stream.getvalue())["decisions"]
            self.assertEqual(row["case"], "Push to releases/2026/december")
            self.assertEqual((row["before"]["state"], row["after"]["state"]), ("runs", "runs"))
            self.assertIn("docs/base-only.md", row["after"]["reason"])
            self.assertEqual(row["expected"], "runs")

    def test_event_expectation_rejects_invalid_states_and_duplicate_workflows(self):
        for flags, message in (
            (["--expect", "ci.yml"], "expected WORKFLOW=STATE"),
            (["--expect", "dir/ci.yml=runs"], "must be workflow filenames"),
            (["--expect", "ci.yml=unknown"], "must be runs, skipped or absent"),
            (["--expect", "ci.yml=runs", "--expect", "ci.yml=skipped"], "duplicate expectation"),
        ):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(main(["--push-event", "event.json", *flags]), 2)
                self.assertIn(message, errors.getvalue())

    def test_push_payload_rejects_unsupported_or_incomplete_events(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "event.json"
            push = {"ref": "refs/heads/main", "before": "a" * 40, "after": "b" * 40}
            for overrides, message in (
                ({"ref": "refs/tags/v1"}, "existing branch ref"),
                ({"before": "0" * 40}, "new and deleted branch pushes"),
                ({"deleted": True}, "new and deleted branch pushes"),
                ({"after": "HEAD"}, "full Git commit hashes"),
                ({"size": 1001}, "large push payload"),
            ):
                with self.subTest(overrides=overrides):
                    path.write_text(json.dumps({**push, **overrides}), encoding="utf-8")
                    with redirect_stderr(io.StringIO()) as errors:
                        self.assertEqual(main(["--repo", root, "--push-event", path.name]), 2)
                    self.assertIn(message, errors.getvalue())
