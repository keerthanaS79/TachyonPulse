import os
import profile
import time
import tempfile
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


def analyze_threads(profile: GeckoProfile, threshold_ms: float) -> tuple[list[ThreadInfo], list[Block], list[str]]:
    notes: list[str] = []
    loop = pick_loop_thread(profile)
    infos: list[ThreadInfo] = []
    blocks: list[Block] = []

    for th in profile.threads:
        role = "event-loop" if th is loop else "worker"
        info = ThreadInfo(th.tid, th.name, role, sum(s is not None for s in th.stacks))

        if th is loop:
            idle_cache: dict[int, bool] = {}

            def busy(s: int, th=th, cache=idle_cache) -> bool:
                v = cache.get(s)
                if v is None:
                    v = cache[s] = not is_idle(th.frames(s))
                return v

            n_busy = sum(1 for s in th.stacks if s is not None and busy(s))
            info.busy_pct = round(100.0 * n_busy / max(1, len(th.stacks)), 1)

            for first, last, dt in _runs(th, busy):
                if last - first + 1 < 2:
                    continue
                dur = th.times[last] + dt - th.times[first]
                if dur >= threshold_ms:
                    blocks.append(
                        _make_block("thread", th, profile.start_ms, first, last, dt, True)
                    )

        infos.append(info)

    if loop is None:
        notes.append(
            "No asyncio event loop found (no BaseEventLoop._run_once frames). "
            "Is the target an asyncio app on the standard loop (not uvloop)?"
        )

    return infos, blocks, notes


def is_task_frame(f: Frame) -> bool:
    """Tachyon's async-aware mode puts the asyncio task itself at the root of each stack."""
    return f.file in ("<task>", "") and f.line == 0


def _task_name(frames: tuple[Frame, ...]) -> str:
    return frames[0].func if frames and is_task_frame(frames[0]) else "?"


def analyze_tasks(profile: GeckoProfile, min_ms: float = 0.0) -> list[Block]:
    
    blocks: list[Block] = []
    for th in profile.threads:
        name_cache: dict[int, str] = {}

        def task_of(s: int, th=th, cache=name_cache) -> str:
            v = cache.get(s)
            if v is None:
                v = cache[s] = _task_name(th.frames(s))
            return v

        for first, last, dt in _runs(th, lambda s: True, split_key=task_of,
                                     gap_factor=8, gap_floor_ms=8.0):
            if last - first + 1 < 2:
                continue
            dur = th.times[last] + dt - th.times[first]
            if dur < min_ms:
                continue
            blk = _make_block(
                "task", th, profile.start_ms, first, last, dt, False,
                task=task_of(th.stacks[first]),
            )
            # coroutine chain = everything after the task frame
            blk.coroutines = [f for f in blk.stack if not is_task_frame(f)]
            blocks.append(blk)
    return blocks


def _overlap(a: Block, b: Block) -> float:
    lo = max(a.start_abs_ms, b.start_abs_ms)
    hi = min(a.start_abs_ms + a.duration_ms, b.start_abs_ms + b.duration_ms)
    return max(0.0, hi - lo)


def merge_blocks(thread_blocks: list[Block], task_runs: list[Block],
                 threshold_ms: float) -> list[Block]:
    
    used: set[int] = set()
    for tb in thread_blocks:
        per_task: Counter = Counter()
        best_run: dict[str, tuple[float, int]] = {}
        for k, run in enumerate(task_runs):
            ov = _overlap(tb, run)
            if ov <= 0:
                continue
            used.add(k)
            per_task[run.task] += ov
            if run.task not in best_run or ov > best_run[run.task][0]:
                best_run[run.task] = (ov, k)
        if per_task:
            task, covered = per_task.most_common(1)[0]
            if covered >= 0.3 * tb.duration_ms:
                tb.task = task
                tb.coroutines = task_runs[best_run[task][1]].coroutines
                tb.source = "thread+task"
    leftovers = [r for k, r in enumerate(task_runs)
                 if k not in used and r.duration_ms >= threshold_ms]
    merged = list(thread_blocks) + leftovers
    merged.sort(key=lambda b: b.start_abs_ms)
    return merged


def analyze(
    thread_profile: str | os.PathLike | None,
    task_profile: str | os.PathLike | None,
    threshold_ms: float = DEFAULT_THRESHOLD_MS,
    pid: int | None = None,
    rate_hz: float | None = None,
    paths_jsonl: str | os.PathLike | None = None,
    thread_start_ms: float | None = None,
) -> Report:
    if not thread_profile and not task_profile:
        raise ValueError("need at least one profile to analyze")
    infos: list[ThreadInfo] = []
    thread_blocks: list[Block] = []
    task_blocks: list[Block] = []
    notes: list[str] = []
    starts: list[float] = []
    duration_ms = 0.0
    resolver = load_path_resolver(paths_jsonl) if paths_jsonl else None

    if thread_profile:
        tp = GeckoProfile(thread_profile, resolver)
        if thread_start_ms is not None:  # see record(): replay() loses the real start time
            tp.start_ms = thread_start_ms
        infos, thread_blocks, notes = analyze_threads(tp, threshold_ms)
        starts.append(tp.start_ms)
        duration_ms = max([duration_ms] + [th.times[-1] for th in tp.threads if th.times])
    if task_profile:
        ap = GeckoProfile(task_profile, resolver)
        task_blocks = analyze_tasks(ap)
        starts.append(ap.start_ms)
        duration_ms = max(duration_ms, *[th.times[-1] for th in ap.threads if th.times], 0.0)

    blocks = merge_blocks(thread_blocks, task_blocks, threshold_ms) if task_profile else thread_blocks
    return Report(
        pid=pid,
        duration_s=round(duration_ms / 1000, 2),
        rate_hz=rate_hz,
        threshold_ms=threshold_ms,
        async_aware=bool(task_profile),
        threads=infos,
        blocks=blocks,
        t0_abs_ms=min(starts),
        notes=notes,
    )



#----Recording (runs the Tachyon profiler against a live PID)

def _attach_cmd(profiler, pid, out, duration, rate, async_aware):
    """Thread view is recorded as a binary profile (it keeps full file paths and
    timestamps, and is tiny); the async-aware view cannot be binary, so it is
    written straight to gecko."""
    cmd = list(profiler) + ["attach", "-o", str(out), "-d", str(duration), "-r", str(rate)]
    if async_aware:
        cmd += ["--gecko", "--async-aware", "--async-mode", "running"]
    else:
        cmd += ["--binary", "-a"]
    return cmd + [str(pid)]


def _run_quiet(cmd) -> None:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if p.returncode != 0:
        tail = "\n".join(p.stdout.strip().splitlines()[-6:])
        raise RuntimeError(f"{' '.join(cmd[2:5])} failed (exit {p.returncode}):\n{tail}")


def record(pid: int, workdir: Path, duration: int, rate: str, async_aware: bool,
           profiler=None) -> tuple[Path, Path | None, Path, float]:
    """Sample the target. With async_aware, run the thread and task profilers side by side.

    Returns (thread gecko json, task gecko json or None, paths jsonl, thread start ms).

    Clock alignment: ``replay`` stamps its Gecko output with the time of the
    conversion, not of the recording, so the thread profile's real start is
    estimated from the moment we launched it plus the start-up delay that the
    task profiler (launched at the same instant) reports exactly.
    """
    profiler = profiler or DEFAULT_PROFILER
    jobs = {"thread": workdir / "threads.bin"}
    if async_aware:
        jobs["task"] = workdir / "tasks.gecko.json"
    procs = {}
    launched: dict[str, float] = {}
    try:
        for name, out in jobs.items():
            launched[name] = time.monotonic() * 1000
            procs[name] = subprocess.Popen(
                _attach_cmd(profiler, pid, out, duration, rate, name == "task"),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
        for name, p in procs.items():
            output, _ = p.communicate()
            if p.returncode != 0 or not jobs[name].exists():
                tail = "\n".join((output or "").strip().splitlines()[-6:])
                raise RuntimeError(
                    f"{name} profiler failed (exit {p.returncode}):\n{tail}\n"
                    "Hint: attaching needs permission to read the target's memory "
                    "(same user, or sudo; check /proc/sys/kernel/yama/ptrace_scope)."
                )
    except BaseException:
        for p in procs.values():
            if p.poll() is None:
                p.terminate()
        raise
    gecko = workdir / "threads.gecko.json"
    paths = workdir / "threads.jsonl"
    _run_quiet(list(profiler) + ["replay", "--gecko", "-o", str(gecko), str(jobs["thread"])])
    _run_quiet(list(profiler) + ["replay", "--jsonl", "-o", str(paths), str(jobs["thread"])])
    thread_start = launched["thread"]
    if "task" in jobs:
        startup = GeckoProfile(jobs["task"]).start_ms - launched["task"]
        thread_start += max(0.0, startup)
    return gecko, jobs.get("task"), paths, thread_start


def rate_to_hz(rate: str) -> float | None:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|khz|hz)?", rate.strip().lower())
    if not m:
        return None
    return float(m.group(1)) * (1000 if (m.group(2) or "").startswith("k") else 1)



#-----Presentation-----

def format_report(r: Report) -> str:
    out: list[str] = []
    head = "TachyonPulse blocker report"
    if r.pid:
        head += f" - PID {r.pid}"
    out.append(head)
    out.append(
        f"  window {r.duration_s}s"
        + (f" @ {r.rate_hz:g} Hz" if r.rate_hz else "")
        + f" | threshold {r.threshold_ms:g} ms | "
        + ("threads + asyncio tasks" if r.async_aware else "threads only (add --async-aware for task names)")
    )
    out.append("")
    out.append("Threads")
    for t in r.threads:
        extra = f"  busy {t.busy_pct}%" if t.busy_pct is not None else ""
        out.append(f"  tid {t.tid}  {t.role:<10} {t.name}  ({t.samples} samples){extra}")
    out.append("")
    for n in r.notes:
        out.append(f"note: {n}")
    if not r.blocks:
        out.append(f"No event-loop blocking longer than {r.threshold_ms:g} ms was observed.")
        return "\n".join(out)
    out.append(f"{len(r.blocks)} event-loop blocking event(s) > {r.threshold_ms:g} ms")
    for n, b in enumerate(r.blocks, 1):
        rel = (b.start_abs_ms - r.t0_abs_ms) / 1000
        out.append("")
        who = f"thread {b.tid}" + (f", {b.task}" if b.task else "")
        out.append(f" #{n} {b.severity:<8} {b.duration_ms:8.1f} ms   at +{rel:.2f}s   {who}   [{b.kind}]")
        out.append(f"    culprit : {b.culprit.func}   {os.path.basename(b.culprit.file)}:{b.culprit.line}"
                   f"   ({b.share:.0%} of {b.samples} samples)")
        if b.code:
            out.append(f"    code    : {b.code}")
        # show your own frames (framework plumbing is in the JSON report)
        chain = [f.func for f in b.stack if kind_of(f.file) == "app"] or \
                [f.func for f in b.stack][-4:]
        if chain:
            out.append("    path    : " + " -> ".join(chain))
        if b.kind == "saturation":
            out.append("    note    : many short callbacks kept the loop busy; no single function is to blame")
    return "\n".join(out)


def run(opts, profiler=None) -> int:
    """Entry point used by the tachyonPulse CLI."""
    threshold = opts.threshold_ms
    if opts.thread_profile or opts.task_profile:  # offline analysis of saved profiles
        report = analyze(opts.thread_profile, opts.task_profile, threshold,
                         paths_jsonl=opts.paths)
    else:
        if opts.pid is None:
            print("error: give a PID, or --thread-profile/--task-profile files", file=sys.stderr)
            return 2
        keep = Path(opts.keep).expanduser() if opts.keep else None
        with tempfile.TemporaryDirectory(prefix="tachyonpulse_") as tmp:
            workdir = keep or Path(tmp)
            workdir.mkdir(parents=True, exist_ok=True)
            print(f"Sampling PID {opts.pid} for {opts.duration}s "
                  f"({'threads + asyncio tasks' if opts.async_aware else 'threads'}) ...",
                  file=sys.stderr)
            try:
                tfile, afile, paths, tstart = record(opts.pid, workdir, opts.duration,
                                                     opts.rate, opts.async_aware, profiler)
            except RuntimeError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            report = analyze(tfile, afile, threshold, pid=opts.pid,
                             rate_hz=rate_to_hz(opts.rate), paths_jsonl=paths,
                             thread_start_ms=tstart)
    print(format_report(report))
    if opts.json:
        Path(opts.json).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        print(f"\nJSON report written to {opts.json}")
    return 0