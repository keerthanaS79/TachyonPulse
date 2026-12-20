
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
        print("\n=== TachyonPulse Performance Report ===")

        for task, values in self.metrics.items():

            total = sum(values)
            avg = total / len(values)
            minimum = min(values)
            maximum = max(values)

            print(f"\nTask: {task}")
            print(f"Count: {len(values)}")
            print(f"Total Time: {total:.6f} seconds")
            print(f"Average Time: {avg:.6f} seconds")
            print(f"Minimum Time: {minimum:.6f} seconds")
            print(f"Maximum Time: {maximum:.6f} seconds")
            print("------------------------------------")


if __name__ == "__main__":

    profiler = TachyonProfiler()

    print("TachyonPulse Profiler Started")

    for i in range(3):
        start = profiler.start()
        time.sleep(1)
        profiler.stop("Test Task", start)

    profiler.report()
