"""Read line coverage from CI artifacts without running the producing tool."""

import json
import xml.etree.ElementTree as ET


def _count(value):
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    if type(value) is int and value >= 0:
        return value
    raise ValueError("invalid line count")


def _counts(covered, total):
    covered, total = _count(covered), _count(total)
    if covered > total:
        raise ValueError("covered lines exceed total")
    return covered, total


def _percent(covered, total):
    covered, total = _counts(covered, total)
    return round(100 * covered / total, 2) if total else None


def _json(data):
    if "totals" in data:  # coverage.py percent_covered may also count branches.
        totals = data["totals"]
        return _percent(totals["covered_lines"], totals["num_statements"])
    if "total" in data:  # Istanbul json-summary
        lines = data["total"]["lines"]
        return _percent(lines["covered"], lines["total"])
    if "summary" in data:  # ReportGenerator
        summary = data["summary"]
        return _percent(summary["coveredlines"], summary["coverablelines"])
    if data.get("type") == "llvm.coverage.json.export":
        covered = total = 0
        for entry in data["data"]:
            lines = entry["totals"]["lines"]
            hit, count = _counts(lines["covered"], lines["count"])
            covered += hit
            total += count
        return _percent(covered, total)
    if "line_covered" in data:  # gcovr --json-summary
        return _percent(data["line_covered"], data["line_total"])
    if "gcovr/format_version" in data:
        covered = total = 0
        for file in data["files"]:
            for line in file["lines"]:
                if not line.get("gcovr/excluded"):
                    covered += _count(line["count"]) > 0
                    total += 1
        return _percent(covered, total)

    # Istanbul coverage-final.json counts a line once, even with multiple statements.
    covered = total = 0
    for file in data.values():
        hits = {}
        for key, count in file["s"].items():
            line = file["statementMap"][key]["start"]["line"]
            hits[line] = _count(count) > 0 or hits.get(line, False)
        covered += sum(hits.values())
        total += len(hits)
    return _percent(covered, total)


def _xml(stream):
    # Keep only report-level totals. JaCoCo repeats LINE counters for each package and class.
    path = []
    result = None
    summary = {}
    for event, node in ET.iterparse(stream, events=("start", "end")):
        if event == "start":
            path.append(node.tag.rsplit("}", 1)[-1])
            continue
        if path == ["coverage"]:  # Cobertura
            if "lines-valid" in node.attrib or "lines-covered" in node.attrib:
                result = _percent(node.attrib["lines-covered"], node.attrib["lines-valid"])
            else:
                rate = float(node.attrib["line-rate"])
                result = round(rate * 100, 2) if 0 <= rate <= 1 else None
        elif path == ["report", "counter"] and node.get("type") == "LINE":
            covered = _count(node.get("covered"))
            result = _percent(covered, covered + _count(node.get("missed")))
        elif len(path) == 3 and path[:2] == ["CoverageReport", "Summary"]:
            summary[path[-1]] = node.text
        node.clear()
        path.pop()
    if summary:
        return _percent(summary["Coveredlines"], summary["Coverablelines"])
    return result


def _text(stream):
    # LCOV may record the same source file for multiple test cases.
    sources = {}
    totals = {}
    source = None
    for raw in stream:
        line = raw.strip()
        if source is None and line.startswith(("lines ", "lines\t")):
            token = line.split()[1]
            if token.endswith("%"):
                value = float(token[:-1])
                return value if 0 <= value <= 100 else None
        if line.startswith("SF:"):
            if source is not None or not line[3:]:
                return None
            source = line[3:]
            hits = sources.setdefault(source, {})
            found = covered = None
        elif source is not None:
            if line.startswith("DA:"):
                number, count, *_ = line[3:].split(",")
                number = _count(number)
                hits[number] = _count(count) > 0 or hits.get(number, False)
            elif line.startswith("LF:"):
                found = _count(line[3:])
            elif line.startswith("LH:"):
                covered = _count(line[3:])
            elif line == "end_of_record":
                if not hits:
                    totals[source] = _counts(covered, found)
                source = None
    if source is not None:
        return None
    for name, hits in sources.items():
        if hits:
            totals[name] = (sum(hits.values()), len(hits))
    return _percent(sum(hit for hit, _ in totals.values()), sum(n for _, n in totals.values()))


def parse_lines_percent(path):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            first = stream.read(1024).lstrip()[:1]
            stream.seek(0)
            if first == "<":
                return _xml(stream)
            if first == "{":
                return _json(json.load(stream))
            return _text(stream)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, ET.ParseError):
        return None
