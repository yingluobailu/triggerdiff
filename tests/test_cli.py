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
