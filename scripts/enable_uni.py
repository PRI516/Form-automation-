import asyncio
import os
import sys
from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from core.database import get_pool, close_pool
from core.university_status import enable_university

async def main():
    await get_pool()
    await enable_university("wtsd")
    print("Re-enabled 'wtsd' university.")
    await close_pool()

if __name__ == "__main__":
    asyncio.run(main())
