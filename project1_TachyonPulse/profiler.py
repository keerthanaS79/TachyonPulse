import time
import threading
from collections import defaultdict


class TachyonProfiler:

    def __init__(self):
        self.metrics = defaultdict(list)
        self.lock = threading.Lock()

    def start(self):
        return time.perf_counter()

    def stop(self, task_name, start_time):
        elapsed = time.perf_counter() - start_time

        with self.lock:
            self.metrics[task_name].append(elapsed)

        return elapsed

    def report(self):
        print("\n=== TachyonPulse Report ===")

        for task, values in self.metrics.items():
            avg = sum(values) / len(values)

            print(f"Task: {task}")
            print(f"Count: {len(values)}")
            print(f"Average: {avg:.6f} seconds")
            print("------------------------")
if __name__ == "__main__":

    profiler = TachyonProfiler()

    print("TachyonPulse Profiler Started")

    start = profiler.start()

    time.sleep(2)

    profiler.stop("Test Task", start)

    profiler.report()