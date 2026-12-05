"""Replay the same event fixtures against two workflow snapshots."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import tomllib

from triggerdiff.snapshot import Repository
from triggerdiff.triggers import Event, evaluate, strings


def read_cases(path, repo):
    with path.open("rb") as file:
        config = tomllib.load(file)
    if config.keys() != {"case"} or not isinstance(config["case"], list) or not config["case"]:
        raise ValueError("provide at least one [[case]] table")
    seen = set()
    for case in config["case"]:
        if not isinstance(case, dict):
            raise ValueError("each case must be a TOML table")
        extra = case.keys() - {"name", "event", "branch", "tag", "activity", "paths", "base", "head"}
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
        yield name, Event(event, ref, kind, activity, tuple(dict.fromkeys(paths)))


def compare(before, after, cases):
    report = []
    for name, event in cases:
        for workflow in sorted(before.keys() | after.keys()):
            old = evaluate(before.get(workflow), event)
            new = evaluate(after.get(workflow), event)
            report.append({"case": name, "workflow": workflow,
                           "before": asdict(old), "after": asdict(new)})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="repository or project directory")
    parser.add_argument("--before", default="HEAD", help="Git revision, worktree, or dir:PATH")
    parser.add_argument("--after", default="worktree", help="Git revision, worktree, or dir:PATH")
    parser.add_argument("--cases", type=Path, default=Path(".triggerdiff.toml"), help="TOML scenario file")
    parser.add_argument("--all", action="store_true", help="include unchanged decisions in text output")
    parser.add_argument("--json", action="store_true", help="emit all rows, including reasons")
    parser.add_argument("--fail-on-change", action="store_true", help="exit 1 if any decision changes")
    args = parser.parse_args(argv)
    try:
        repo = Repository(args.repo)
        before = repo.workflows(args.before)
        after = repo.workflows(args.after)
        if not (before or after):
            raise ValueError("no workflow files in either snapshot")
        report = compare(before, after, read_cases(repo.root / args.cases, repo))
    except (OSError, ValueError) as error:
        print(f"triggerdiff: {error}", file=sys.stderr)
        return 2

    changes = [row for row in report if row["before"]["state"] != row["after"]["state"]]
    unknown = any(row[side]["state"] == "unknown" for row in report for side in ("before", "after"))
    if args.json:
        print(json.dumps({"schema_version": 1, "decisions": report}, indent=2))
    else:
        for row in report:
            old, new = row["before"], row["after"]
            if args.all or old["state"] != new["state"] or old["state"] == "unknown":
                print(f"{row['case']!r} / {row['workflow']!r}: {old['state']} -> {new['state']}")
                print(f"  before  {old['reason']}")
                print(f"  after   {new['reason']}")
        print(f"{len(changes)} changed / {len(report)} decisions")
    if unknown:
        return 2
    return int(args.fail_on_change and bool(changes))


if __name__ == "__main__":
    raise SystemExit(main())
