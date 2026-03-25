from fastapi import FastAPI
from contextlib import asynccontextmanager
import uvicorn
import asyncio
import json
import sys

# Windows requires ProactorEventLoop for subprocesses (needed by Playwright/browser-use)
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    # Force UTF-8 encoding for stdout/stderr to prevent emoji crashes
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    sys.stderr.reconfigure(encoding='utf-8', errors='backslashreplace')
from config import HOST, PORT, DEBUG, MACHINE_ID
from api.routes import router
from core.browser_pool import browser_pool
from core.database import init_schema, close_pool, claim_next_job
from api.routes import process_job_background

worker_task = None


async def worker_loop():
    """Background worker that polls for queued jobs and processes them."""
    print(">> [Worker] Started polling for jobs...")
    while True:
        try:
            # 1. Check if we have browser capacity
            if browser_pool.available_slots > 0:
                # 2. Try to claim a job from DB for THIS machine
                job = await claim_next_job(machine_id=MACHINE_ID)
                if job:
                    # 3. Process it in background (without awaiting completion here)
                    # We pass the job to the existing processor logic
                    # Note: process_job_background is async, so we create a task
                    asyncio.create_task(
                        process_job_background(
                            job["job_id"], 
                            job["university"], 
                            json.loads(job["payload"]),
                            job.get("applicationid"),
                        )
                    )
                    continue  # Check for more jobs immediately

            # If no slots or no jobs, wait a bit
            await asyncio.sleep(2)
            
        except asyncio.CancelledError:
            print(">> [Worker] Stopping...")
            break
        except Exception as e:
            print(f">> [Worker] Error in loop: {e}")
            await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    print(">> ApplyStack API starting...")
    await init_schema()
    
    # Mark any jobs that were 'running' when the server stopped on THIS machine as 'failed'
    from core.database import fail_stale_jobs
    count = await fail_stale_jobs(machine_id=MACHINE_ID)
    if count > 0:
        print(f">> [Cleanup] Marked {count} stale jobs as FAILED due to server restart.")
    
    # Start the worker
    global worker_task
    worker_task = asyncio.create_task(worker_loop())
    
    yield
    # Shutdown
    if worker_task:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
            
    await close_pool()
    print(">> Shutting down...")


app = FastAPI(
    title="ApplyStack - University Application API",
    description="Automated university application form filling service",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(router, prefix="/api/v1")


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "active_jobs": browser_pool.active_count,
        "available_slots": browser_pool.available_slots,
    }


if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=DEBUG)