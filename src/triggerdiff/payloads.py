"""Construct replay scenarios from GitHub Actions event payloads."""

import json
import re

from triggerdiff.triggers import Event


def read_payload(path):
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("GitHub event JSON must contain an object")
    return payload


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", value) is not None


def read_pr_event(path, repo):
    payload = read_payload(path)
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
    if not (valid_hash(base) and valid_hash(head)):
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


def read_push_event(path, repo):
    payload = read_payload(path)
    ref = payload.get("ref")
    prefix = "refs/heads/"
    if not isinstance(ref, str) or not ref.startswith(prefix) or not ref[len(prefix):].strip():
        raise ValueError("push event replay requires an existing branch ref (refs/heads/...)")
    before, after = payload.get("before"), payload.get("after")
    if not (valid_hash(before) and valid_hash(after)):
        raise ValueError("push event before and after must contain full Git commit hashes")
    if payload.get("created") or payload.get("deleted") or not all(int(sha, 16) for sha in (before, after)):
        raise ValueError("new and deleted branch pushes need an explicit TOML scenario")
    size = payload.get("size")
    commits = payload.get("commits")
    if (type(size) is int and size > 1000) or (isinstance(commits, list) and len(commits) > 1000):
        raise ValueError("large push payload: GitHub can bypass path filters for pushes over 1000 commits")
    try:
        before, after = repo.commit(before), repo.commit(after)
    except ValueError as error:
        raise ValueError(f"cannot resolve push history ({error}); fetch both before and after commits "
                         "(actions/checkout fetch-depth: 0 for ordinary pushes)") from error
    branch = ref[len(prefix):]
    paths = repo.changed_paths(before, after)
    return before, after, (f"Push to {branch}", Event("push", branch, paths=paths), {})
