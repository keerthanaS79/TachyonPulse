from fastapi import FastAPI
app = FastAPI()
leak=[]
@app.get("/leak")
def leak_memory():
    global leak
    leak.append("x" * 10**6)  # Append 1MB of data to the list
    return {"item: " + str(len(leak)) + "MB of memory leaked."}