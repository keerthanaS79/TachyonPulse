
import argparse
import subprocess
import sys
from pathlib import Path


def start_sampler(pid, duration, output):
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "profiling.sampling",
        "attach",
        "--flamegraph",
        "-d", str(duration),
        "-o", str(output_path),
        str(pid)
    ]

    print("================================")
    print("       TACHYONPULSE SAMPLER")
    print("================================")
    print("Target PID:", pid)
    print("Duration:", duration, "seconds")
    print("Output:", output_path)
    print("Starting external profiler...")

    try:
        subprocess.run(command, check=True)
        print("Profiling completed!")
        print("Saved output:", output_path)

    except subprocess.CalledProcessError as error:
        print("Profiling failed.")
        print("Exit code:", error.returncode)

    except FileNotFoundError:
        print("Python profiling module was not found.")

    except KeyboardInterrupt:
        print("Profiling stopped by user.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="TachyonPulse External Sampler Engine"
    )

    parser.add_argument(
        "--pid",
        type=int,
        required=True,
        help="PID of the running Python application"
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=10,
        help="Profiling duration in seconds"
    )

    parser.add_argument(
        "--output",
        default="output/profile.html",
        help="Output flamegraph file"
    )

    args = parser.parse_args()

    if args.pid <= 0 or args.duration <= 0:
        parser.error("PID and duration must be positive numbers.")

    start_sampler(
        args.pid,
        args.duration,
        args.output
    )
