
import asyncio
import threading
import time
import os

# Store data to simulate memory growth
memory_data = []


# CPU-intensive task
def cpu_task():
    print("CPU task started")

    total = 0
    for i in range(2_000_000):
        total += i

    print("CPU task completed")


# Background thread
def background_worker():
    while True:
        cpu_task()
        time.sleep(2)


# Async task
async def async_worker():
    while True:
        print("Async task running")
        await asyncio.sleep(2)


# Event loop blocking task
async def event_loop_blocker():
    print("Event loop blocker started")

    time.sleep(3)

    print("Event loop blocker completed")


# Main application
async def main():
    print("TachyonPulse Target Application Started")
    print("Process ID:", os.getpid())

    # Start background thread
    thread = threading.Thread(
        target=background_worker,
        daemon=True
    )
    thread.start()

    # Simulate memory growth
    for i in range(100):
        memory_data.append("TachyonPulse" * 1000)
        await asyncio.sleep(1)

    # Run asynchronous tasks
    await asyncio.gather(
        async_worker(),
        event_loop_blocker()
    )


if __name__ == "__main__":
    asyncio.run(main())
