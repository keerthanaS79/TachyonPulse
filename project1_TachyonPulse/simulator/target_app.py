import asyncio
import time
import random
from fastapi import FastAPI

app = FastAPI()
leak=[]
@app.get("/leak")
async def leak_memory():
    global leak
    leak.append("x" * 10**6)  # Append 1MB of data to the list
    return {"item: " + str(len(leak)) + "MB of memory leaked."}

@app.get("/cpu")
async def cpu_spike():
    # Simulate CPU spike by performing a large number of calculations
    result = sum(i * i for i in range(10**7))
    return {"result": result, "message": "CPU spike simulated."}

@app.get("/block")
async def block_loop():
    await asyncio.sleep(0.05)  # Block for 0.05 seconds
    return {"message": "Blocking operation completed."}

@app.get("/choas")
async def chaos():
    # Simulate chaos by randomly choosing an operation to perform
    operations =random.choice([leak_memory, cpu_spike, block_loop])
    if operations=="leak_memory":
        return await leak_memory(random.randint(1, 10))
    if operations=="cpu_spike":
        return await cpu_spike(random.uniform(0.5, 2.0))
    if operations=="block_loop":
        return await block_loop()
