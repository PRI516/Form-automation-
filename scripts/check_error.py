import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_pool, close_pool

async def main():
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT error FROM jobs WHERE job_id = '9d47f5cf-5a2c-4cfc-a311-db85a1a062f6'")
            row = await cur.fetchone()
            print("ERROR for job 9d47f5cf-5a2c-4cfc-a311-db85a1a062f6:")
            print(row[0])
                
    await close_pool()

if __name__ == "__main__":
    asyncio.run(main())
