"""Explain event, activity, ref and path gates without executing workflows."""

from dataclasses import dataclass
import re

import yaml

from triggerdiff.patterns import matches, tokens


class WorkflowLoader(yaml.SafeLoader):
    """Preserve the GitHub Actions key 'on' and reject ambiguous mappings."""


WorkflowLoader.yaml_implicit_resolvers = {
    key: [(tag, regex) for tag, regex in resolvers if tag != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
WorkflowLoader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf"))


def unique_mapping(loader, node):
    items = {}
    for key, value in loader.construct_pairs(node):
        if not isinstance(key, str):
            raise ValueError("workflow mapping keys must be strings")
        if key in items:
            raise ValueError(f"duplicate workflow key {key!r}")
        items[key] = value
    return items


WorkflowLoader.add_constructor("tag:yaml.org,2002:map", unique_mapping)
PR_TYPES = ("opened", "synchronize", "reopened")


@dataclass(frozen=True)
class Event:
    event: str
    ref: str
    ref_kind: str = "branch"
    activity: str = "opened"
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str


def read_event(document, event):
    workflow = yaml.load(document, Loader=WorkflowLoader)
    if not isinstance(workflow, dict) or "on" not in workflow:
        raise ValueError("expected a workflow mapping with an 'on' key")
    triggers = workflow["on"]
    if isinstance(triggers, str):
        triggers = [triggers]
    if isinstance(triggers, list) and all(isinstance(item, str) for item in triggers):
        return {} if event in triggers else None
    if not isinstance(triggers, dict):
        raise ValueError("'on' must be an event, event list or event mapping")
    if event not in triggers:
        return None
    config = triggers[event]
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ValueError(f"on.{event} must be a mapping")
    return config


def strings(items, label):
    if not isinstance(items, list) or not all(isinstance(item, str) and item for item in items):
        raise ValueError(f"{label} must be a list of nonempty strings")
    return items


class Filter:
    def __init__(self, config, key):
        self.key = key + "-ignore" if key + "-ignore" in config else key
        self.ignore = self.key.endswith("-ignore")
        if self.ignore and key in config:
            raise ValueError(f"cannot combine {key} and {self.key}")
        self.patterns = strings(config[self.key], self.key)
        if not self.patterns:
            raise ValueError(f"{self.key} has no patterns")
        if self.ignore and any(p.startswith("!") for p in self.patterns):
            raise ValueError(f"{self.key} does not support negative patterns")
        if all(p.startswith("!") for p in self.patterns):
            raise ValueError(f"{self.key} needs at least one positive pattern")
        for p in self.patterns:
            tokens(p[1:] if p.startswith("!") else p)

    def verdict(self, value):
        for number, pattern in reversed(list(enumerate(self.patterns, start=1))):
            negative = pattern.startswith("!")
            if matches(pattern[1:] if negative else pattern, value):
                return not (negative or self.ignore), f"{self.key}[{number}] {pattern!r}"
        return self.ignore, f"no {self.key} pattern matched"


def explain(config, event):
    allowed = {"branches", "branches-ignore", "paths", "paths-ignore"}
    if event.event == "push":
        allowed |= {"tags", "tags-ignore"}
    else:
        allowed.add("types")
    unsupported = config.keys() - allowed
    if unsupported:
        raise ValueError("unsupported event keys: " + ", ".join(sorted(unsupported)))
    filters = {key: Filter(config, key) for key in ("branches", "tags", "paths")
               if key in config or key + "-ignore" in config}

    reasons = []
    if event.event == "pull_request":
        types = strings(config["types"], "types") if "types" in config else PR_TYPES
        if event.activity not in types:
            return Decision("skipped", f"activity {event.activity!r} is outside {', '.join(types)}")
        reasons.append(f"activity {event.activity!r} allowed")

    key = "tags" if event.ref_kind == "tag" else "branches"
    if key in filters:
        accepted, rule = filters[key].verdict(event.ref)
        reason = f"{event.ref_kind} {event.ref!r}: {rule}"
        if not accepted:
            return Decision("skipped", reason)
        reasons.append(reason)
    elif event.event == "push" and ("tags" in filters or "branches" in filters):
        return Decision("skipped", f"push filters only select the other ref kind ({event.ref_kind!r} excluded)")

    if "paths" in filters and event.ref_kind != "tag":
        if not event.paths:
            return Decision("skipped", "path filter has no changed files")
        # Hosting-side ordering and limits may differ from a local Git diff.
        if len(event.paths) >= 300:
            return Decision("unknown", "large path list: GitHub may cap or reorder the server-side diff")
        for path in event.paths:
            accepted, rule = filters["paths"].verdict(path)
            if accepted:
                reasons.append(f"{path!r}: {rule}")
                break
        else:
            example = event.paths[0]
            return Decision("skipped", f"all {len(event.paths)} path(s) excluded; "
                            f"{example!r}: {filters['paths'].verdict(example)[1]}")
    elif "paths" in filters:
        reasons.append("path filters ignored for tag pushes")
    return Decision("runs", "; ".join(reasons) or f"on.{event.event} has no filters")


def evaluate(document, event):
    if document is None:
        return Decision("absent", "workflow file is absent")
    try:
        config = read_event(document, event.event)
        if config is None:
            return Decision("skipped", f"on.{event.event} is absent")
        return explain(config, event)
    except (ValueError, yaml.YAMLError, RecursionError) as error:
        return Decision("unknown", str(error))
