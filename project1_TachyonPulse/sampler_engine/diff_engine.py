from __future__ import annotations
import html
import json
import math
import re
from collections import Counter
from pathlib import Path


from blocker_detector import kind_of, rate_to_hz
from flamegraph_server import is_idle_leaf, parse_frame

_COMPREHENSION = ("<genexpr>", "<listcomp>", "<dictcomp>", "<setcomp>")


class Profile:

    __slots__ = ("self_", "total", "lines", "samples", "bad_lines", "has_tasks")

    def __init__(self):
        self.self_: Counter = Counter()   
        self.total: Counter = Counter()   
        self.lines: Counter = Counter()   
        self.samples = 0
        self.bad_lines = 0
        self.has_tasks = False


def load(path: str | Path) -> Profile:
    p = Profile()
    seen_frames: dict[str, tuple | None] = {}  # each distinct frame text is parsed once
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            stack, _, count_text = raw.strip().rpartition(" ")
            if not stack or not count_text.isdigit():
                p.bad_lines += bool(raw.strip())
                continue
            parts = stack.split(";")
            if is_idle_leaf(parts[-1]):
                continue
            count = int(count_text)
            in_stack = set()          # recursion must not count a function twice
            leaf, leaf_line = None, 0
            for part in parts:
                try:
                    frame = seen_frames[part]
                except KeyError:
                    name, file, line = parse_frame(part)
                    if name.startswith("<task>"):
                        p.has_tasks = True
                    # thread ids and task names differ between runs: not functions
                    real = file and file != "<task>"
                    frame = seen_frames[part] = (file, name, line) if real else None
                if frame is None:
                    continue
                file, name, line = frame
                # a <genexpr> belongs to the function you wrote, so blame that one
                if not (leaf and name.endswith(_COMPREHENSION)):
                    leaf = (file, name)
                    in_stack.add(leaf)
                leaf_line = line
            if leaf is None:
                continue
            p.samples += count
            p.self_[leaf] += count
            p.lines[leaf, leaf_line] += count
            for fn in in_stack:
                p.total[fn] += count
    if not p.samples:
        raise ValueError(f"{path}: no CPU samples found (is it a collapsed-stacks file?)")
    return p


def _parts(file: str) -> list[str]:
    return [x for x in re.split(r"[/\\]", file) if x]


def align_files(a: Profile, b: Profile) -> dict[str, str]:
    
    def group(p: Profile):
        out: dict[tuple, list[str]] = {}
        for file in {f for f, _ in p.total}:
            out.setdefault((_parts(file)[-1], kind_of(file)), []).append(file)
        return out

    def tail(x: str, y: str) -> int:
        n = 0
        for i, j in zip(reversed(_parts(x)), reversed(_parts(y))):
            if i != j:
                break
            n += 1
        return n

    mapping: dict[str, str] = {}
    old = group(a)
    for key, new_files in group(b).items():
        pairs = sorted(((tail(x, y), x, y) for x in old.get(key, ()) for y in new_files),
                       key=lambda t: (-t[0], t[1], t[2]))
        used: set[str] = set()
        for _, x, y in pairs:
            if x not in used and y not in mapping:
                mapping[y] = x
                used.add(x)
    return mapping


def compare(a: Profile, b: Profile, *, requests_a: int | None = None,
            requests_b: int | None = None, rate_hz: float = 1000.0,
            min_change: float = 10.0, min_share: float = 0.5, z_min: float = 3.0) -> dict:
    
    if bool(requests_a) != bool(requests_b):
        raise ValueError("give both --requests-a and --requests-b, or neither")
    per_request = bool(requests_a)
    if per_request:
        wa, wb = 1000 / rate_hz / requests_a, 1000 / rate_hz / requests_b
    else:
        wa, wb = 100 / a.samples, 100 / b.samples
    floor = a.samples * wa * min_share / 100

    def z_score(x: int, y: int) -> float:
        if per_request:  # two Poisson rates
            var = x / requests_a ** 2 + y / requests_b ** 2
            diff = y / requests_b - x / requests_a
        else:            # two proportions
            pool = (x + y) / (a.samples + b.samples)
            var = pool * (1 - pool) * (1 / a.samples + 1 / b.samples)
            diff = y / b.samples - x / a.samples
        return diff / math.sqrt(var) if var > 0 else 0.0

    def moved(x: int, y: int) -> int:
        """+1 significantly more expensive, -1 significantly cheaper, 0 no real change."""
        before, delta = x * wa, y * wb - x * wa
        if abs(delta) < floor or abs(delta) < before * min_change / 100:
            return 0
        z = z_score(x, y)
        return 1 if z >= z_min else -1 if z <= -z_min else 0

    mapping = align_files(a, b)

    def rekey(c: Counter) -> Counter:
        out: Counter = Counter()
        for (file, name), n in c.items():
            out[mapping.get(file, file), name] += n
        return out

    self_b, total_b = rekey(b.self_), rekey(b.total)
    hot: dict[tuple, tuple[int, int]] = {}  # function -> (samples, line) in B
    for ((file, name), line), n in b.lines.items():
        key = (mapping.get(file, file), name)
        if n > hot.get(key, (0, 0))[0]:
            hot[key] = (n, line)

    rows = []
    for fn in a.total.keys() | total_b.keys():
        sa, sb, ta, tb = a.self_[fn], self_b[fn], a.total[fn], total_b[fn]
        by_self, by_total = moved(sa, sb), moved(ta, tb)
        if by_self > 0:
            status = "NEW" if not ta else "REGRESSED"
        elif by_total > 0 and kind_of(fn[0]) == "app":
            status = "VIA CALLEE"  # slower because of something it calls
        elif by_self < 0:
            status = "REMOVED" if not tb else "IMPROVED" if per_request else "SHARE DOWN"
        else:
            continue
        rows.append({
            "status": status, "function": fn[1], "file": fn[0], "kind": kind_of(fn[0]),
            "hot_line": hot.get(fn, (0, 0))[1],
            "self_before": round(sa * wa, 3), "self_after": round(sb * wb, 3),
            "self_delta": round(sb * wb - sa * wa, 3),
            "total_delta": round(tb * wb - ta * wa, 3),
            "z": round(z_score(sa, sb), 1),
        })

    order = {"REGRESSED": 0, "NEW": 0, "VIA CALLEE": 1, "SHARE DOWN": 2, "IMPROVED": 2, "REMOVED": 2}
    rows.sort(key=lambda r: (order[r["status"]], -abs(r["self_delta"]), -r["total_delta"], r["function"]))

    notes = []
    if not per_request:
        notes.append("Values are shares of CPU. If one function gets faster, the others' share rises "
                     "without any code change. Use --requests-a/--requests-b for absolute numbers.")
    if min(a.samples, b.samples) < 1000:
        notes.append("Fewer than 1000 samples in a snapshot: small regressions may be missed.")
    if a.has_tasks or b.has_tasks:
        notes.append("Recorded with --tasks, which is not CPU-only. Re-record with --mode cpu.")
    if a.bad_lines or b.bad_lines:
        notes.append(f"Skipped unreadable lines: A={a.bad_lines}, B={b.bad_lines}.")

    total = None
    if per_request:
        total = {"before": round(a.samples * wa, 3), "after": round(b.samples * wb, 3)}
    return {
        "unit": "ms/request" if per_request else "% of CPU",
        "samples": {"a": a.samples, "b": b.samples},
        "cpu_total": total,
        "regressions": sum(r["status"] in ("REGRESSED", "NEW") for r in rows),
        "rows": rows,
        "notes": notes,
    }


def format_report(r: dict, top: int = 20, color: bool = False) -> str:
    paint = {"REGRESSED": "31;1", "NEW": "31;1", "VIA CALLEE": "33", "IMPROVED": "32",
             "REMOVED": "32", "SHARE DOWN": "2"}
    out = ["TachyonPulse differential report",
           f"  samples A={r['samples']['a']}  B={r['samples']['b']}  unit: {r['unit']}"]
    if r["cpu_total"]:
        out.append(f"  total CPU: {r['cpu_total']['before']} -> {r['cpu_total']['after']} ms/request")
    out.append("")
    if not r["rows"]:
        out.append("No significant CPU change between the two snapshots.")
    else:
        out.append(f"  {'status':<11}{'self A':>9}{'self B':>9}{'self +/-':>10}{'total +/-':>11}  function (file:hot line)")
        for row in r["rows"][:top]:
            status = f"{row['status']:<11}"
            if color:
                status = f"\033[{paint[row['status']]}m{status}\033[0m"
            where = Path(row["file"]).name + (f":{row['hot_line']}" if row["hot_line"] else "")
            out.append(f"  {status}{row['self_before']:>9.2f}{row['self_after']:>9.2f}"
                       f"{row['self_delta']:>+10.2f}{row['total_delta']:>+11.2f}  {row['function']} ({where})")
        if len(r["rows"]) > top:
            out.append(f"  ... {len(r['rows']) - top} more (use --top or --json)")
    out.append("")
    out.append(f"{r['regressions']} function(s) regressed.")
    out += [f"note: {n}" for n in r["notes"]]
    return "\n".join(out)


def to_html(r: dict) -> str:
    """One self-contained page: attach it to a pull request or CI run."""
    esc = html.escape
    peak = max((abs(row["self_delta"]) for row in r["rows"]), default=0) or 1
    body = []
    for row in r["rows"]:
        tone = {"REGRESSED": "#d33", "NEW": "#d33", "VIA CALLEE": "#c80"}.get(row["status"], "#2a8")
        body.append(
            f"<tr><td style='color:{tone}'><b>{row['status']}</b></td>"
            f"<td><code>{esc(row['function'])}</code><br><small>{esc(row['file'])}:{row['hot_line']}</small></td>"
            f"<td>{row['self_before']}</td><td>{row['self_after']}</td><td>{row['self_delta']:+}</td>"
            f"<td>{row['total_delta']:+}</td>"
            f"<td><div style='background:{tone};height:10px;width:{150 * abs(row['self_delta']) / peak:.0f}px'>"
            "</div></td></tr>")
    notes = "".join(f"<p><small>{esc(n)}</small></p>" for n in r["notes"])
    return (
        "<!doctype html>"
        "<meta charset='utf-8'>"
        "<title>TachyonPulse diff</title>"
        "<style>"
        "body{font:14px system-ui;margin:24px}table{border-collapse:collapse}"
        "td,th{border-bottom:1px solid #ddd;padding:6px 12px;text-align:left}"
        "</style>"
        f"<h2>TachyonPulse diff: {r['regressions']} function(s) regressed</h2>"
        f"<p>Unit: {esc(r['unit'])}</p><table><tr><th>Status</th><th>Function</th><th>Self A</th>"
        "<th>Self B</th><th>Self &Delta;</th><th>Total &Delta;</th><th></th></tr>"
        f"{''.join(body)}</table>{notes}")


def run(opts) -> int:
    
    import sys

    try:
        rate = rate_to_hz(opts.rate)
        if not rate:
            raise ValueError(f"bad --rate {opts.rate!r}")
        if any(n is not None and n <= 0 for n in (opts.requests_a, opts.requests_b)):
            raise ValueError("request counts must be positive")
        report = compare(load(opts.before), load(opts.after), requests_a=opts.requests_a,
                         requests_b=opts.requests_b, rate_hz=rate,
                         min_change=opts.min_change, min_share=opts.min_share)
        print(format_report(report, opts.top, color=sys.stdout.isatty()))
        if opts.json:
            Path(opts.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        if opts.html:
            Path(opts.html).write_text(to_html(report), encoding="utf-8")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 1 if opts.fail_on_regression and report["regressions"] else 0