import unittest

from triggerdiff.patterns import matches
from triggerdiff.triggers import Event, evaluate


class PatternTests(unittest.TestCase):
    def test_documented_examples(self):
        for pattern, yes, no in [
            ("feature/*", "feature/work", "feature/work/nested"),
            ("**/README.md", "README.md", "x/README.md/else"),
            ("docs/**/*.md", "docs/about.md", "docs/x/about.txt"),
            ("docs/**/*.md", "docs/x/about.md", "x/docs/about.md"),
            ("**/docs/**", "dir/docs/nested/page", "dir/doc/page"),
            ("*.jsx?", "page.js", "src/page.js"),
            ("*.jsx?", "page.jsx", "page.j"),
            ("v[12].[0-9]+.[0-9]+", "v1.10.11", "v3.1.0"),
            (r"release/v1\+test", "release/v1+test", "release/v111test"),
            (r"\!literal", "!literal", "literal"),
        ]:
            with self.subTest(pattern=pattern, path=yes):
                self.assertTrue(matches(pattern, yes))
                self.assertFalse(matches(pattern, no))

    def test_wildcards_handle_ambiguous_prefixes(self):
        self.assertTrue(matches("*a*a*a*a*abc", "aaaaaaabc"))
        self.assertFalse(matches("*a*a*a*a*abcd", "aaaaaaabc"))
        self.assertTrue(matches("x+xy", "xxxxxy"))
        self.assertFalse(matches("x+xy", "xy"))


class TriggerTests(unittest.TestCase):
    def test_event_forms_and_absence(self):
        for doc in ('on: pull_request', 'on: [push, pull_request]', 'on: {pull_request: null}'):
            self.assertEqual(evaluate(doc, Event("pull_request", "main")).state, "runs")
        self.assertEqual(evaluate("on: push", Event("pull_request", "main")).state, "skipped")
        self.assertEqual(evaluate(None, Event("pull_request", "main")).state, "absent")

    def test_default_and_explicit_activity(self):
        event = Event("pull_request", "main", activity="closed")
        self.assertEqual(evaluate("on: pull_request", event).state, "skipped")
        doc = "on:\n  pull_request:\n    types: [closed]"
        self.assertEqual(evaluate(doc, event).state, "runs")

    def test_order_sensitive_path_rules_and_branch_gate(self):
        doc = """on:
  pull_request:
    branches: [main]
    paths: ['**', '!docs/**', docs/api.yml]
"""
        for branch, paths, expected in [
            ("main", ("src/main.go",), "runs"),
            ("main", ("docs/readme.md",), "skipped"),
            ("main", ("docs/api.yml",), "runs"),
            ("main", (), "skipped"),
            ("dev", ("docs/api.yml",), "skipped"),
        ]:
            decision = evaluate(doc, Event("pull_request", branch, paths=paths))
            self.assertEqual(decision.state, expected, decision.reason)
        self.assertIn("paths[3]", evaluate(doc, Event("pull_request", "main", paths=("docs/api.yml",))).reason)

    def test_ignore_filters_need_only_one_nonexcluded_path(self):
        doc = "on:\n  push:\n    branches-ignore: ['releases/**']\n    paths-ignore: ['docs/**']"
        self.assertEqual(evaluate(doc, Event("push", "main", paths=("docs/readme", "source"))).state, "runs")
        self.assertEqual(evaluate(doc, Event("push", "main", paths=("docs/readme",))).state, "skipped")
        self.assertEqual(evaluate(doc, Event("push", "releases/next", paths=("source",))).state, "skipped")

    def test_push_branch_and_tag_filters_are_distinct(self):
        doc = "on:\n  push:\n    tags: ['v[0-9]+']\n    paths: ['src/**']"
        self.assertEqual(evaluate(doc, Event("push", "main", paths=("src/main",))).state, "skipped")
        self.assertEqual(evaluate(doc, Event("push", "v12", "tag", paths=("docs/readme",))).state, "runs")
        self.assertEqual(evaluate(doc, Event("push", "v1.2", "tag")).state, "skipped")

    def test_indeterminate_rules_are_visible(self):
        for doc in (
            "on: push\non: pull_request",
            "on: [push,",
            "on:\n  push:\n    paths: [true]",
            "on:\n  push:\n    paths: ['!only-negative']",
            "on:\n  push:\n    paths: ['**']\n    paths-ignore: [docs]",
            "on:\n  push:\n    unknown-filter: [example]",
        ):
            with self.subTest(doc=doc):
                self.assertEqual(evaluate(doc, Event("push", "main")).state, "unknown")
        large = Event("push", "main", paths=tuple(f"src/{i}" for i in range(300)))
        self.assertEqual(evaluate("on:\n  push:\n    paths: ['src/**']", large).state, "unknown")
