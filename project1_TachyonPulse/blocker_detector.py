import os
import time
import sys
import subprocess
import json
import re
import linecache
from pathlib import Path
from typing import NamedTuple
from collections import Counter
from dataclasses import dataclass, field


DEFAULT_THRESHOLD_MS=20.0
DEFAULT_PROFILER=[sys.executable,"-m","profiling.sampling"]

BLOCKING_SHARE=0.5

#----GECKO PROFILE PARSING----

class Frame(NamedTuple):
    func: str
    file: str
    line: int

    @property
    def short(self) -> str:
        return f"{self.func} ({os.path.basename(self.file) or '?'}:{self.line})"

    def as_dict(self) -> dict:
        return {"func": self.func, "file": self.file, "line": self.line}


_STDLIB_RE = re.compile(r"[/\\]lib(?:64)?[/\\]python3(?:\.\d+)?t?[/\\]|[/\\]Lib[/\\]")


def kind_of(file: str) -> str:
    """Classify a source file: task | stdlib | lib (third party) | app (your code)."""
    if file in ("<task>", ""):
        return "task"
    if file.startswith("<frozen"):
        return "stdlib"
    if "site-packages" in file or "dist-packages" in file:
        return "lib"
    if _STDLIB_RE.search(file):
        return "stdlib"
    return "app"


class GeckoThread:
    """One thread track of a Gecko profile, with stacks decoded on demand."""

    def __init__(self, raw: dict, shared_strings: list[str], resolver: dict | None = None):
        self._resolver = resolver or {}
        self.tid = raw.get("tid")
        self.name = raw.get("name") or f"thread-{self.tid}"
        self.is_main = bool(raw.get("isMainThread"))
        strings = raw.get("stringArray") or shared_strings
        self._strings = strings
        self._frame_table = raw["frameTable"]
        self._func_table = raw["funcTable"]
        self._stack_table = raw["stackTable"]
        samples = raw["samples"]
        self.times: list[float] = samples["time"]  # ms since profile start
        self.stacks: list[int | None] = samples["stack"]
        self._cache: dict[int, tuple[Frame, ...]] = {}

    def _string(self, idx) -> str:
        return "" if idx is None else self._strings[idx]

    def frames(self, stack_idx: int | None) -> tuple[Frame, ...]:
        """Root-first tuple of frames for a stack index."""
        if stack_idx is None:
            return ()
        cached = self._cache.get(stack_idx)
        if cached is not None:
            return cached
        st, ft, fu = self._stack_table, self._frame_table, self._func_table
        chain: list[Frame] = []
        i: int | None = stack_idx
        while i is not None:
            f = st["frame"][i]
            func_i = ft["func"][f]
            func = self._string(fu["name"][func_i])
            file = self._string(fu["fileName"][func_i])

            # Gecko only stores the file's basename; recover the full path if we can.

            file = self._resolver.get((func, file), file)
            chain.append(Frame(func, file, ft["line"][f] or 0))
            i = st["prefix"][i]
        result = tuple(reversed(chain))
        self._cache[stack_idx] = result
        return result

    def unique_stacks(self) -> set[int]:
        return {s for s in self.stacks if s is not None}

    def load_path_resolver(jsonl_path: str | os.PathLike) -> dict[tuple[str, str], str]:
        """Map (function name, file basename) -> full path using a Tachyon JSONL profile."""
        strings: dict[int, str] = {}
        resolver: dict[tuple[str, str], str] = {}
        for line in Path(jsonl_path).read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec.get("type") == "string_table":
                for e in rec["strings"]:
                    strings[e["str_id"]] = e["value"]
            elif rec.get("type") == "frame_table":
                for fr in rec["frames"]:
                    path = strings.get(fr["path_str_id"], "")
                    func = strings.get(fr["func_str_id"], "")
                    resolver.setdefault((func, os.path.basename(path)), path)
        return resolver


class GeckoProfile:
    def __init__(self, path: str | os.PathLike, resolver: dict | None = None):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        shared = data.get("shared", {}).get("stringArray", [])
        self.start_ms: float = data["meta"]["startTime"]  # monotonic clock, ms
        self.threads = [GeckoThread(t, shared, resolver) for t in data["threads"]]

@dataclass
class Block:
    source: str  # "thread", "task" or "thread+task"
    tid: int | None
    thread_name: str
    start_abs_ms: float
    duration_ms: float
    samples: int
    kind: str  # "blocking" | "saturation"
    share: float  # share of the run's samples that sit in the culprit function
    culprit: Frame
    stack: list[Frame]
    code: str = ""
    task: str | None = None
    coroutines: list[Frame] = field(default_factory=list)

    @property
    def severity(self) -> str:
        if self.duration_ms >= 100:
            return "CRITICAL"
        if self.duration_ms >= 50:
            return "HIGH"
        return "WARNING"


@dataclass
class ThreadInfo:
    tid: int | None
    name: str
    role: str  # "event-loop" | "worker"
    samples: int
    busy_pct: float | None = None


@dataclass
class Report:
    pid: int | None
    duration_s: float
    rate_hz: float | None
    threshold_ms: float
    async_aware: bool
    threads: list[ThreadInfo]
    blocks: list[Block]
    t0_abs_ms: float
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        def fr(f: Frame) -> dict:
            return f.as_dict()

        blocks = []
        for n, b in enumerate(self.blocks, 1):
            blocks.append(
                {
                    "id": n,
                    "severity": b.severity,
                    "kind": b.kind,
                    "source": b.source,
                    "start_s": round((b.start_abs_ms - self.t0_abs_ms) / 1000, 4),
                    "duration_ms": round(b.duration_ms, 2),
                    "samples": b.samples,
                    "share": round(b.share, 3),
                    "tid": b.tid,
                    "thread": b.thread_name,
                    "task": b.task,
                    "culprit": {**fr(b.culprit), "code": b.code},
                    "stack": [fr(f) for f in b.stack],
                    "coroutines": [fr(f) for f in b.coroutines],
                }
            )
        return {
            "pid": self.pid,
            "duration_s": self.duration_s,
            "rate_hz": self.rate_hz,
            "threshold_ms": self.threshold_ms,
            "async_aware": self.async_aware,
            "threads": [t.__dict__ for t in self.threads],
            "blocks": blocks,
            "notes": self.notes,
        }


#----result types----

@dataclass
class Block:
    source: str  # "thread", "task" or "thread+task"
    tid: int | None
    thread_name: str
    start_abs_ms: float
    duration_ms: float
    samples: int
    kind: str  # "blocking" | "saturation"
    share: float  # share of the run's samples that sit in the culprit function
    culprit: Frame
    stack: list[Frame]
    code: str = ""
    task: str | None = None
    coroutines: list[Frame] = field(default_factory=list)

    @property
    def severity(self) -> str:
        if self.duration_ms >= 100:
            return "CRITICAL"
        if self.duration_ms >= 50:
            return "HIGH"
        return "WARNING"


@dataclass
class ThreadInfo:
    tid: int | None
    name: str
    role: str  # "event-loop" | "worker"
    samples: int
    busy_pct: float | None = None


@dataclass
class Report:
    pid: int | None
    duration_s: float
    rate_hz: float | None
    threshold_ms: float
    async_aware: bool
    threads: list[ThreadInfo]
    blocks: list[Block]
    t0_abs_ms: float
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        def fr(f: Frame) -> dict:
            return f.as_dict()

        blocks = []
        for n, b in enumerate(self.blocks, 1):
            blocks.append(
                {
                    "id": n,
                    "severity": b.severity,
                    "kind": b.kind,
                    "source": b.source,
                    "start_s": round((b.start_abs_ms - self.t0_abs_ms) / 1000, 4),
                    "duration_ms": round(b.duration_ms, 2),
                    "samples": b.samples,
                    "share": round(b.share, 3),
                    "tid": b.tid,
                    "thread": b.thread_name,
                    "task": b.task,
                    "culprit": {**fr(b.culprit), "code": b.code},
                    "stack": [fr(f) for f in b.stack],
                    "coroutines": [fr(f) for f in b.coroutines],
                }
            )
        return {
            "pid": self.pid,
            "duration_s": self.duration_s,
            "rate_hz": self.rate_hz,
            "threshold_ms": self.threshold_ms,
            "async_aware": self.async_aware,
            "threads": [t.__dict__ for t in self.threads],
            "blocks": blocks,
            "notes": self.notes,
        }


#----analysis-----

def is_idle(frames: tuple[Frame, ...]) -> bool:
    """True when the thread is parked in the event loop's selector (waiting for I/O)."""
    if not frames:
        return True
    leaf = frames[-1]
    base = os.path.basename(leaf.file)
    if base == "selectors.py" and "select" in leaf.func.lower():
        return True
    if base == "windows_events.py" and "poll" in leaf.func.lower():
        return True
    return False


def _is_loop_frame(f: Frame) -> bool:
    return f.func.endswith("_run_once") and os.path.basename(f.file) == "base_events.py"


_COMPREHENSION = ("<genexpr>", "<listcomp>", "<dictcomp>", "<setcomp>")


def _pick_culprit(frames: tuple[Frame, ...]) -> Frame:
    """Deepest frame in your own code, else deepest third-party frame, else the leaf.

    Generator expressions and comprehensions are skipped so the blame lands on the
    function you wrote (``cpu_spike``), not on its inner ``<genexpr>``.
    """
    for wanted in ("app", "lib"):
        for f in reversed(frames):
            if kind_of(f.file) == wanted and not f.func.endswith(_COMPREHENSION):
                return f
    return frames[-1]


def _callback_part(frames: tuple[Frame, ...]) -> tuple[Frame, ...]:
    """Drop the loop plumbing: keep what the loop called (frames after Handle._run)."""
    for i in range(len(frames) - 1, -1, -1):
        f = frames[i]
        if f.func.endswith("Handle._run") and os.path.basename(f.file) == "events.py":
            return frames[i + 1 :] or frames
    return frames


def _source_line(f: Frame) -> str:
    if not f.file or f.file.startswith("<") or f.line <= 0:
        return ""
    return linecache.getline(f.file, f.line).strip()


def _median(values: list[float], default: float) -> float:
    values = sorted(values)
    return values[len(values) // 2] if values else default


def _make_block(
    source: str,
    th: GeckoThread,
    profile_start: float,
    first: int,
    last: int,
    dt: float,
    trim_callback: bool,
    task: str | None = None,
) -> Block:
    stacks = th.stacks[first : last + 1]
    per_culprit: Counter = Counter()
    by_culprit_stack: dict[tuple, Counter] = {}
    for s in stacks:
        frames = th.frames(s)
        c = _pick_culprit(frames)
        key = (c.func, c.file)
        per_culprit[key] += 1
        by_culprit_stack.setdefault(key, Counter())[s] += 1
    top_key, top_n = per_culprit.most_common(1)[0]
    rep_idx = by_culprit_stack[top_key].most_common(1)[0][0]
    frames = th.frames(rep_idx)
    culprit = next(
        (f for f in reversed(frames) if (f.func, f.file) == top_key), frames[-1]
    )
    stack = _callback_part(frames) if trim_callback else frames
    share = top_n / len(stacks)
    return Block(
        source=source,
        tid=th.tid,
        thread_name=th.name,
        start_abs_ms=profile_start + th.times[first],
        duration_ms=th.times[last] + dt - th.times[first],
        samples=len(stacks),
        kind="blocking" if share >= BLOCKING_SHARE else "saturation",
        share=share,
        culprit=culprit,
        stack=list(stack),
        code=_source_line(culprit),
        task=task,
    )


def _runs(th: GeckoThread, keep, split_key=None, gap_factor: float = 10, gap_floor_ms: float = 25.0):
    """Yield (first, last, dt) index ranges of consecutive samples where keep(stack) holds.

    A run is also cut when two neighbouring samples are further apart than
    max(gap_factor * dt, gap_floor_ms): the sampler itself stalled, so we cannot
    claim anything about what the thread did in between.
    """
    times, stacks = th.times, th.stacks
    n = len(times)
    dt = _median([times[i + 1] - times[i] for i in range(min(n - 1, 2000))], 1.0)
    gap = max(gap_factor * dt, gap_floor_ms)
    i = 0
    while i < n:
        if stacks[i] is None or not keep(stacks[i]):
            i += 1
            continue
        key = split_key(stacks[i]) if split_key else None
        j = i
        while (
            j + 1 < n
            and stacks[j + 1] is not None
            and keep(stacks[j + 1])
            and times[j + 1] - times[j] <= gap
            and (split_key is None or split_key(stacks[j + 1]) == key)
        ):
            j += 1
        yield i, j, dt
        i = j + 1


def pick_loop_thread(profile: GeckoProfile) -> GeckoThread | None:
    best, best_n = None, 0
    for th in profile.threads:
        stacks = th.unique_stacks()
        loop_stacks = {s for s in stacks if any(_is_loop_frame(f) for f in th.frames(s))}
        n = sum(1 for s in th.stacks if s in loop_stacks)
        if n > best_n:
            best, best_n = th, n
    return best
    