"""Standalone coverage of changed lines for Pages and S3."""

from html import escape

from render import read_asset


def code_rows(file_id, source, covered, missing):
    # Include two context lines on each side, merging overlapping ranges.
    previous = 0
    for changed in sorted(covered | missing):
        start = max(previous + 1, changed - 2)
        if previous and start > previous + 1:
            yield '<span class="gap">…</span>'
        end = max(changed, min(len(source), changed + 2))
        for number in range(start, end + 1):
            anchor = f"{file_id}-L{number}"
            text = source[number - 1] if number <= len(source) else "Source unavailable"
            state = mark = label = color = ""
            if number in missing:
                state, mark, label, color = "miss", "×", "Uncovered", "bad"
            elif number in covered:
                state, mark, label, color = "hit", "✓", "Covered", "good"
            yield (
                f'<span class="row {state}" id="{anchor}"><a href="#{anchor}">{number}</a>'
                f'<i class="{color}">{mark}</i>{escape(text)}<em class="{color}">{label}</em></span>'
            )
        previous = end


def file_section(path, rows, missing):
    if not missing:
        status = '<span class="good">Fully covered</span>'
    elif len(missing) == 1:
        status = f'Missing line &nbsp;<b class="bad">{min(missing)}</b>'
    else:
        status = f'<span class="bad">{len(missing)} uncovered</span>'
    return f"""<details open><summary><span class="file">
<svg class="arrow" viewBox="0 0 20 20"><path d="M5 8l5 5 5-5"/></svg>
<svg viewBox="0 0 20 20"><path d="M4 2h7l5 5v11H4z M11 2v5h5"/></svg>
{escape(path)}</span><span class="filedata">{status}</span></summary>
<pre>{rows}</pre></details>"""


def summary(data, first_missing):
    total = data["total_num_lines"]
    if not total:
        return '<p class="empty">No changed lines with coverage data.</p>'
    missing = data["total_num_violations"]
    covered = total - missing
    count = f"{total} changed lines" if total != 1 else "1 changed line"
    jump = f'<a href="#{first_missing}" class="bad">{missing} uncovered ↓</a>' if first_missing else "0 uncovered"
    return f"""<section class="stats"><strong>{data['total_percent_covered']}%</strong>
<div class="meter"><div class="key"><b>{count}</b>
<div><span class="good">{covered} covered</span> &nbsp; · &nbsp; {jump}</div></div>
<div class="track"><i style="flex:{covered}"></i><i class="missing" style="flex:{missing}"></i></div>
</div></section>"""


def report(current, name, labels, base, data, source_lines):
    if "branch_key" in current:  # S3
        dashboard, branch = "../../../../index.html", "../../index.html"
    else:  # Pages
        dashboard, branch = "../../index.html", f"../../branches/{current['slug']}/index.html"

    switches = []
    for sha, label in labels.items():
        active = ' aria-current="page"' if sha == base else ""
        switches.append(f'<a href="diff-cover-{sha}.html" title="{sha}"{active}>vs {escape(label)}</a>')

    sections = []
    first_missing = None
    for index, (path, stats) in enumerate(sorted(data["src_stats"].items())):
        covered = set(stats["covered_lines"])
        missing = set(stats["violation_lines"])
        if not covered and not missing:
            continue
        file_id = f"file-{index}"
        if missing and not first_missing:
            first_missing = f"{file_id}-L{min(missing)}"
        rows = code_rows(file_id, source_lines(path), covered, missing)
        sections.append(file_section(path, "".join(rows), missing))

    run = f"#{escape(str(current['pipeline_id']))}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Diff coverage · {run} vs {escape(labels[base])}</title>
<style>{read_asset("diff.css")}</style></head>
<body><main><nav><a href="{dashboard}">{escape(name)} Coverage</a><span>/</span>
<a href="{branch}">{escape(current['branch'])}</a><span>/</span><b>{run}</b></nav>
<div class="heading"><h1>Diff coverage</h1><div class="switch">{''.join(switches)}</div></div>
{summary(data, first_missing)}
{''.join(sections)}
</main></body></html>"""
