import asyncio
import os
import sys

# Windows requires ProactorEventLoop for subprocesses
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_pool, close_pool
import config

async def main():
    print("CURRENT config.MACHINE_ID:", config.MACHINE_ID)
    
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT job_id, status, machine_id, created_at FROM jobs ORDER BY created_at DESC LIMIT 5")
            rows = await cur.fetchall()
            print("\nRecent jobs:")
            for r in rows:
                print(r)
                
    await close_pool()

if __name__ == "__main__":
    asyncio.run(main())
