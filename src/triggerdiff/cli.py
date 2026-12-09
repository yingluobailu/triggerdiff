"""Replay the same event fixtures against two workflow snapshots."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
import tomllib

from triggerdiff.report import markdown
from triggerdiff.snapshot import Repository
from triggerdiff.triggers import Event, evaluate, strings


def read_expectations(case, name):
    expectations = case.get("expect", {})
    if not isinstance(expectations, dict):
        raise ValueError(f"{name}: expect must map workflow filenames to states")
    for workflow, state in expectations.items():
        if not workflow.endswith((".yml", ".yaml")) or "/" in workflow or "\\" in workflow:
            raise ValueError(f"{name}: expect keys must be workflow filenames such as ci.yml")
        if state not in ("runs", "skipped", "absent"):
            raise ValueError(f"{name}: expected state for {workflow!r} must be runs, skipped or absent")
    return expectations


def read_cases(path, repo):
    with path.open("rb") as file:
        config = tomllib.load(file)
    if config.keys() != {"case"} or not isinstance(config["case"], list) or not config["case"]:
        raise ValueError("provide at least one [[case]] table")
    seen = set()
    for case in config["case"]:
        if not isinstance(case, dict):
            raise ValueError("each case must be a TOML table")
        extra = case.keys() - {"name", "event", "branch", "tag", "activity", "paths", "base", "head", "expect"}
        if extra:
            raise ValueError(f"unknown case keys: {', '.join(sorted(extra))}")
        name = case.get("name")
        if not isinstance(name, str) or not name or name in seen:
            raise ValueError("case names must be nonempty and unique")
        seen.add(name)
        event = case.get("event")
        if event not in ("push", "pull_request"):
            raise ValueError(f"{name}: event must be push or pull_request")
        kinds = case.keys() & {"branch", "tag"}
        if len(kinds) != 1 or (event == "pull_request" and "tag" in kinds):
            raise ValueError(f"{name}: set one branch or (for push) tag")
        kind, = kinds
        ref = case[kind]
        if not isinstance(ref, str) or not ref or ref.startswith("refs/"):
            raise ValueError(f"{name}: use the short ref name without refs/")
        activity = case.get("activity", "opened")
        if not isinstance(activity, str) or not activity or (event == "push" and "activity" in case):
            raise ValueError(f"{name}: activity is only available for pull_request")
        if "base" in case or "head" in case:
            if "paths" in case or not all(isinstance(case.get(k), str) and case[k] for k in ("base", "head")):
                raise ValueError(f"{name}: provide both base and head, or paths")
            paths = repo.changed(event, case["base"], case["head"])
        else:
            if kind != "tag" and "paths" not in case:
                raise ValueError(f"{name}: provide paths (possibly empty) or base and head")
            paths = tuple(strings(case.get("paths", []), "paths"))
            if any(p.startswith(("/", "./", "../")) or "\0" in p for p in paths):
                raise ValueError(f"{name}: paths must be relative to the repository root")
        yield name, Event(event, ref, kind, activity, tuple(dict.fromkeys(paths))), read_expectations(case, name)


def read_pr_event(path, repo):
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    try:
        pull = payload["pull_request"]
        action = payload["action"]
        base = pull["base"]["sha"]
        branch = pull["base"]["ref"]
        head = pull["head"]["sha"]
    except (KeyError, TypeError) as error:
        raise ValueError("PR event must contain action, pull_request.base (sha and ref) and pull_request.head.sha") from error
    if not isinstance(action, str) or not action.strip():
        raise ValueError("PR event action must be a nonempty string")
    if not isinstance(branch, str) or not branch.strip() or branch.startswith("refs/"):
        raise ValueError("PR event base.ref must be a short branch name")
    if any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", sha)
           for sha in (base, head)):
        raise ValueError("PR event base and head must contain full Git commit hashes")
    try:
        base, head = repo.commit(base), repo.commit(head)
        ancestor = repo.merge_base(base, head)
    except ValueError as error:
        raise ValueError(f"cannot resolve PR history ({error}); fetch the base, head and their ancestors "
                         "(actions/checkout fetch-depth: 0)") from error
    paths = repo.changed_paths(ancestor, head)
    number = payload.get("number")
    name = f"PR #{number}" if type(number) is int and number > 0 else "Pull request"
    return ancestor, head, (name, Event("pull_request", branch, activity=action, paths=paths), {})


def compare(before, after, cases):
    report = []
    workflows = before.keys() | after.keys()
    for name, event, expectations in cases:
        for workflow in sorted(workflows | expectations.keys()):
            old = evaluate(before.get(workflow), event)
            new = evaluate(after.get(workflow), event)
            row = {"case": name, "workflow": workflow, "before": asdict(old), "after": asdict(new)}
            if workflow in expectations:
                row["expected"] = expectations[workflow]
            report.append(row)
    return report


def expectation_failed(row):
    return "expected" in row and row["expected"] != row["after"]["state"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="repository or project directory")
    parser.add_argument("--before", help="Git revision, worktree, or dir:PATH (default: HEAD or PR merge base)")
    parser.add_argument("--after", help="Git revision, worktree, or dir:PATH (default: worktree or PR head)")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--cases", type=Path, help="TOML scenario file (default: .triggerdiff.toml)")
    source.add_argument("--pr-event", type=Path, help="GitHub pull_request event JSON, such as GITHUB_EVENT_PATH")
    parser.add_argument("--all", action="store_true", help="include unchanged decisions in text and Markdown output")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit all rows, including reasons")
    output.add_argument("--markdown", action="store_true", help="emit a Markdown report for a GitHub job summary")
    parser.add_argument("--fail-on-change", action="store_true", help="exit 1 if any decision changes")
    args = parser.parse_args(argv)
    try:
        repo = Repository(args.repo)
        if args.pr_event is not None:
            default_before, default_after, case = read_pr_event(repo.root / args.pr_event, repo)
            cases = [case]
        else:
            default_before, default_after = "HEAD", "worktree"
            cases = list(read_cases(repo.root / (args.cases or ".triggerdiff.toml"), repo))
        before = repo.workflows(args.before or default_before)
        after = repo.workflows(args.after or default_after)
        if not (before or after or any(expectations for _, _, expectations in cases)):
            raise ValueError("no workflow files in either snapshot")
        report = compare(before, after, cases)
    except (OSError, ValueError) as error:
        print(f"triggerdiff: {error}", file=sys.stderr)
        return 2

    changes = [row for row in report if row["before"]["state"] != row["after"]["state"]]
    unknown = any(row[side]["state"] == "unknown" for row in report for side in ("before", "after"))
    checked = [row for row in report if "expected" in row]
    failed = [row for row in checked if expectation_failed(row)]
    if args.json:
        print(json.dumps({"schema_version": 1, "decisions": report}, indent=2))
    else:
        visible = [row for row in report if args.all or row["before"]["state"] != row["after"]["state"]
                   or row["after"]["state"] == "unknown" or expectation_failed(row)]
        summary = [f"{len(changes)} changed / {len(report)} decisions"]
        if checked:
            summary.append(f"{len(failed)} failed / {len(checked)} expectations")
        if args.markdown:
            print(markdown(visible, summary))
        else:
            for row in visible:
                old, new = row["before"], row["after"]
                expected = row.get("expected")
                print(f"{row['case']!r} / {row['workflow']!r}: {old['state']} -> {new['state']}")
                print(f"  before  {old['reason']}")
                print(f"  after   {new['reason']}")
                if expected is not None:
                    result = "failed" if expectation_failed(row) else "met"
                    print(f"  expect  {expected} ({result})")
            print("\n".join(summary))
    if unknown:
        return 2
    return int(bool(failed) or (args.fail_on_change and bool(changes)))


if __name__ == "__main__":
    raise SystemExit(main())
