"""Match the documented GitHub Actions filter syntax against a whole string."""

from functools import lru_cache
import re


@lru_cache(maxsize=512)
def tokens(pattern):
    if not pattern:
        raise ValueError("empty filter pattern")
    result = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        i += 1
        if char == "*":
            if pattern[i:i + 2] == "*/":
                result.append(("directories", None))
                i += 2
            elif pattern[i:i + 1] == "*":
                result.append(("globstar", None))
                i += 1
            else:
                result.append(("star", None))
            continue
        if char == "[":
            end = pattern.find("]", i)
            body = pattern[i:end] if end >= 0 else ""
            if not re.fullmatch(r"(?:[a-zA-Z0-9](?:-[a-zA-Z0-9])?)+", body):
                raise ValueError(f"unsupported filter character class in {pattern!r}")
            try:
                ranges = re.compile(f"[{body}]")
            except re.error as error:
                raise ValueError(f"invalid filter character class in {pattern!r}") from error
            atom = frozenset(ch for ch in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                             if ranges.fullmatch(ch))
            i = end + 1
        else:
            if char == "\\":
                if i == len(pattern):
                    raise ValueError(f"trailing escape in {pattern!r}")
                char = pattern[i]
                i += 1
            elif char in "?+]":
                raise ValueError(f"unexpected {char!r} in {pattern!r}")
            atom = frozenset((char,))
        op = "literal"
        if pattern[i:i + 1] in ("?", "+"):
            op = "optional" if pattern[i] == "?" else "repeat"
            i += 1
        result.append((op, atom))
    return tuple(result)


def matches(pattern, value):
    # Track reachable positions after each token. Wildcards never backtrack.
    positions = {0}
    for op, atom in tokens(pattern):
        if not positions:
            return False
        if op == "globstar":
            positions = set(range(min(positions), len(value) + 1))
        elif op == "directories":
            positions |= {i + 1 for i in range(min(positions), len(value)) if value[i] == "/"}
        elif op == "star":
            expanded = set()
            for start in sorted(positions):
                for i in range(start, len(value) + 1):
                    if i in expanded:
                        break
                    expanded.add(i)
                    if i == len(value) or value[i] == "/":
                        break
            positions = expanded
        else:
            next_positions = {i + 1 for i in positions if i < len(value) and value[i] in atom}
            if op == "repeat":
                for i in sorted(next_positions):
                    while i < len(value) and value[i] in atom and i + 1 not in next_positions:
                        i += 1
                        next_positions.add(i)
            positions = next_positions | positions if op == "optional" else next_positions
    return len(value) in positions
