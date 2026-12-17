import asyncio
import time
import random
from fastapi import FastAPI

app = FastAPI()
leak=[]
@app.get("/leak")
async def leak_memory():
    
    leak.append("x" * 10**6)  # Append 1MB of data to the list
    return {"message": f"{len(leak)} MB of memory leaked."}

@app.get("/cpu")
async def cpu_spike():
    # Simulate CPU spike by performing a large number of calculations
    result = sum(i * i for i in range(10**7))
    return {"result": result, "message": "CPU spike simulated."}

@app.get("/block")
async def block_loop():
    await asyncio.sleep(0.2)  # Block for 0.2 seconds
    return {"message": "Blocking operation completed."}

@app.get("/choas")
async def chaos():
    # Simulate chaos by randomly choosing an operation to perform
    operation =random.choice([leak_memory, cpu_spike, block_loop])
    return await operation()
    
