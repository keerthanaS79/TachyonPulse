import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

PROFILER = [sys.executable, "-m", "profiling.sampling"]


def check_target(pid):
    if pid <= 0:
        sys.exit("Error: PID must be a positive number")
        
    if os.name!="nt":
        try:
            os.kill(pid,0)
        except ProcessLookupError:
            sys.exit(f"error: no process with PID{pid}")
        except PermissionError:
            pass


def run_profiler(args):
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

def dump(opts):
    args = ["dump"]
    if opts.tasks:
        args += ["--async-aware", "--async-mode", "all"]
    else:
        args += ["--all-threads"]
    run_profiler(args + [str(opts.pid)])


def record(opts):
    out= Path(opts.output)
    args=["attach","--collapsed","-o",str(out),"-d",str(opts.duration),"-r",opts.rate]
    if opts.tasks:
        args +=["--async-aware","--async-mode","all"]
    else:
        args += ["--all-threads"]
    run_profiler(args + [str(opts.pid)])
    if not out.exists() or out.stat().st_size == 0:
        sys.exit("Error: no stacks were captured")
    lines = out.read_text(encoding="utf-8").splitlines()
    print(f"Recorded {len(lines)} stacks to {out}")

#-------blocker code--------

def blockers(opts):
    import blocker_detector

    if opts.pid is not None:
        check_target(opts.pid)
    code = blocker_detector.run(opts, PROFILER)
    if code:
        sys.exit(code)

#-------flamegraph code--------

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

def main():
    if sys.version_info < (3, 15):
        sys.exit("Error: TachyonPulse requires Python 3.15 or higher")
    common =argparse.ArgumentParser(add_help=False)
    common.add_argument("pid",type=int,help="PID of the target process" )
    common.add_argument("--tasks",action="store_true",help="follow asyncio tasks instead of threads")
    parser = argparse.ArgumentParser(description="Attach to a live Python process")
    sub=parser.add_subparsers(dest="command",required=True)

    p=sub.add_parser("dump",parents=[common],help="dump the current stacks of the target process")
    p.set_defaults(func=dump)

    p=sub.add_parser("record",parents=[common],help="sample raw stacks to a file for later analysis")
    p.add_argument("-o","--output",help="output file for stacks")
    p.add_argument("-d","--duration",type=int,default=20,help="duration of sampling in seconds")
    p.add_argument("-r","--rate",default="1khz",help="sampling rate in Hz")
    p.set_defaults(func=record)

    opts=parser.parse_args()
    check_target(opts.pid)
    opts.func(opts)


if __name__ == "__main__":
    main()

