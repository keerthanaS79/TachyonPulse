import argparse
import os
import subprocess
import sys
from pathlib import Path

PROFILER = [sys.executable, "-m", "profiling.sampling"]


def require_python_315():
    if sys.version_info < (3, 15):
        sys.exit("Error: TachyonPulse requires Python 3.15 or higher to attach to a process")


def check_target(pid):
    if pid <= 0:
        sys.exit("Error: PID must be a positive number")
    if os.name != "nt":
        try:
            os.kill(pid, 0) 
        except ProcessLookupError:
            sys.exit(f"Error: no process with PID {pid}")
        except PermissionError:
            pass  


def run_profiler(args):
    require_python_315()
    try:
        code = subprocess.run(PROFILER + args).returncode
    except KeyboardInterrupt:
        sys.exit("Profiler interrupted by user")
    if code != 0:
        sys.exit(f"Profiler exited with code {code}")


def sample_collapsed(pid, out, duration, rate, tasks, mode="wall", async_mode="all"):
    """Sample a live process into a collapsed-stacks file (one line per distinct stack)."""
    args = ["attach", "--collapsed", "-o", str(out), "-d", str(duration), "-r", str(rate)]
    if tasks:
        args += ["--async-aware", "--async-mode", async_mode]
    else:
        args += ["--all-threads", "--mode", mode]  # --mode cannot be combined with --async-aware
    run_profiler(args + [str(pid)])
    out = Path(out)
    if not out.exists() or out.stat().st_size == 0:
        sys.exit("Error: no stacks were captured")
    return len(out.read_text(encoding="utf-8").splitlines())


#-----dump code------
def dump(opts):
    args = ["dump"]
    if opts.tasks:
        args += ["--async-aware", "--async-mode", "all"]
    else:
        args += ["--all-threads"]
    run_profiler(args + [str(opts.pid)])


#----record code------

def record(opts):
    out = Path(opts.output or f"tachyon_{opts.pid}.collapsed")
    n = sample_collapsed(opts.pid, out, opts.duration, opts.rate, opts.tasks,
                         mode=opts.mode, async_mode="all")
    print(f"Recorded {n} stacks to {out}")


#------blocker code------
def blockers(opts):
    import blocker_detector

    if opts.pid is not None:
        check_target(opts.pid)
        require_python_315()
    code = blocker_detector.run(opts, PROFILER)
    if code:
        sys.exit(code)


# -----flamegraph code------
def flamegraph(opts):
    import flamegraph_server
    from blocker_detector import rate_to_hz

    if opts.input:
        collapsed = Path(opts.input)
    else:
        if opts.pid is None:
            sys.exit("Error: give a PID to sample, or -i/--input with an existing collapsed-stacks file")
        check_target(opts.pid)
        collapsed = Path(opts.save or f"tachyon_{opts.pid}.collapsed")
        print(f"Sampling PID {opts.pid} for {opts.duration}s "
              f"({'asyncio tasks' if opts.tasks else opts.mode + ' mode, all threads'}) ...")
        n = sample_collapsed(opts.pid, collapsed, opts.duration, opts.rate, opts.tasks,
                             mode=opts.mode, async_mode="running")
        print(f"Recorded {n} distinct stacks to {collapsed}")
    hz = rate_to_hz(opts.rate)
    flamegraph_server.serve(collapsed, port=opts.port, host=opts.host, blockers=opts.blockers,
                            interval_ms=(1000 / hz if hz else None),
                            open_browser=not opts.no_browser, ui=opts.ui)

#-------compare code------

def diff(opts):
    import diff_engine

    code = diff_engine.run(opts)
    if code:
        sys.exit(code)

#----livestream code------

def live(opts):
    check_target(opts.pid)
    require_python_315()
    import live_stream
    from blocker_detector import rate_to_hz

    hz = rate_to_hz(opts.rate)
    if not hz or opts.every <= 0:
        sys.exit("Error: --rate and --every must be positive")
    live_stream.serve_live(opts.pid, hz, mode=opts.mode, every_s=opts.every, port=opts.port,
                           host=opts.host, blockers=opts.blockers,
                           open_browser=not opts.no_browser, save=opts.save)


def main():
    parser = argparse.ArgumentParser(description="Attach to a live Python process")
    sub = parser.add_subparsers(dest="command", required=True)

    pid_arg = argparse.ArgumentParser(add_help=False)
    pid_arg.add_argument("pid", type=int, help="PID of the target process")

    def sampling_args(p, duration):
        p.add_argument("-d", "--duration", type=int, default=duration, help="seconds to sample")
        p.add_argument("-r", "--rate", default="1khz", help="sampling rate, e.g. 1khz or 5000")

    # dump
    p = sub.add_parser("dump", parents=[pid_arg], help="dump the current stacks of the target process")
    p.add_argument("--tasks", action="store_true", help="follow asyncio tasks instead of threads")
    p.set_defaults(func=dump)

    # record
    p = sub.add_parser("record", parents=[pid_arg], help="sample raw stacks to a file for later analysis")
    p.add_argument("--tasks", action="store_true", help="follow asyncio tasks instead of threads")
    p.add_argument("-o", "--output", help="output file for stacks (default tachyon_<pid>.collapsed)")
    p.add_argument("--mode", choices=["wall", "cpu"], default="wall",
                   help="wall = all time incl. waiting, cpu = only time on CPU (thread mode only)")
    sampling_args(p, 20)
    p.set_defaults(func=record)

    # blockers
    p = sub.add_parser("blockers", help="flag functions that block the asyncio event loop")
    p.add_argument("pid", type=int, nargs="?", help="PID of the target process")
    p.add_argument("--async-aware", action="store_true",
                   help="also trace asyncio tasks/coroutines (names the task that blocked the loop)")
    p.add_argument("--threshold-ms", type=float, default=20.0,
                   help="report event-loop blocks longer than this (default 20)")
    p.add_argument("--json", metavar="FILE", help="also write the report as JSON (feeds the flamegraph UI)")
    p.add_argument("--keep", metavar="DIR", help="keep the raw profiles in DIR")
    p.add_argument("--thread-profile", help="analyse a saved thread profile (gecko .json) instead of attaching")
    p.add_argument("--task-profile", help="analyse a saved async-aware profile (gecko .json)")
    p.add_argument("--paths", help="jsonl profile used to restore full file paths for --thread-profile")
    sampling_args(p, 10)
    p.set_defaults(func=blockers)

    # flamegraph
    p = sub.add_parser("flamegraph", help="interactive flamegraph web UI")
    p.add_argument("pid", type=int, nargs="?", help="PID to sample first (omit when using --input)")
    p.add_argument("-i", "--input", help="serve an existing collapsed-stacks file from `record`")
    p.add_argument("--save", metavar="FILE", help="where to store the sampled stacks (default tachyon_<pid>.collapsed)")
    p.add_argument("--tasks", action="store_true", help="follow asyncio tasks instead of threads")
    p.add_argument("--mode", choices=["wall", "cpu"], default="cpu",
                   help="cpu (default) shows where CPU time goes; wall also includes waiting")
    p.add_argument("--blockers", metavar="REPORT", help="blockers --json report to show beside the graph")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1", help="interface to listen on (default: this machine only)")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    p.add_argument("--ui", choices=["auto", "react", "html"], default="auto",
                   help="auto = React app if built (frontend/dist), otherwise the single-file HTML page")
    sampling_args(p, 15)
    p.set_defaults(func=flamegraph)

    # diff

    p = sub.add_parser("diff", help="compare two CPU snapshots (commit A vs commit B)")
    p.add_argument("before", help="collapsed stacks of commit A (record --mode cpu)")
    p.add_argument("after", help="collapsed stacks of commit B")
    p.add_argument("--requests-a", type=int, help="requests served while recording A")
    p.add_argument("--requests-b", type=int, help="requests served while recording B")
    p.add_argument("-r", "--rate", default="1khz", help="sampling rate used by record")
    p.add_argument("--min-change", type=float, default=10.0, help="ignore changes below this %% of the old value")
    p.add_argument("--min-share", type=float, default=0.5, help="ignore changes below this %% of A's total CPU")
    p.add_argument("--top", type=int, default=20, help="rows to print")
    p.add_argument("--json", metavar="FILE", help="also write the result as JSON")
    p.add_argument("--html", metavar="FILE", help="also write a self-contained HTML report")
    p.add_argument("--fail-on-regression", action="store_true", help="exit 1 if anything regressed (for CI)")
    p.set_defaults(func=diff)

    # live
    p = sub.add_parser("live", parents=[pid_arg], help="stream the flamegraph to the browser over WebSockets")
    p.add_argument("--every", type=float, default=2.0, help="seconds between updates (default 2)")
    p.add_argument("-r", "--rate", default="1khz", help="sampling rate, e.g. 1khz or 5000")
    p.add_argument("--mode", choices=["cpu", "wall"], default="cpu")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1", help="interface to listen on")
    p.add_argument("--blockers", metavar="REPORT", help="blockers --json report to show beside the graph")
    p.add_argument("--save", metavar="FILE", help="on exit, save all samples as collapsed stacks")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    p.set_defaults(func=live)

    opts = parser.parse_args()
    if opts.command in ("dump", "record"):
        check_target(opts.pid)
    opts.func(opts)


if __name__ == "__main__":
    main()
