"""Render trigger decisions as GitHub-flavored Markdown."""

from string import punctuation


TABLE_ESCAPES = str.maketrans({char: f"&#{ord(char)};" for char in punctuation if char not in "./-"})


def table_cell(value):
    # Keep paths, patterns and parser diagnostics as literal text inside the table.
    return " ".join(value.splitlines()).translate(TABLE_ESCAPES)


def markdown(rows, summary):
    lines = ["## Triggerdiff", "", *(f"- {line}" for line in summary)]
    if rows:
        lines.extend((
            "",
            "| Scenario | Workflow | Before | After | Expectation |",
            "| --- | --- | --- | --- | --- |",
        ))
    for row in rows:
        old, new = row["before"], row["after"]
        expected = row.get("expected")
        expectation = ""
        if expected is not None:
            result = "met" if expected == new["state"] else "failed"
            expectation = f"`{expected}` ({result})"
        cells = (
            table_cell(row["case"]),
            table_cell(row["workflow"]),
            f"`{old['state']}`<br>{table_cell(old['reason'])}",
            f"`{new['state']}`<br>{table_cell(new['reason'])}",
            expectation,
        )
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
