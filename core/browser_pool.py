import asyncio
from config import MAX_CONCURRENT_BROWSERS

class BrowserPool:
    """Manages concurrent browser sessions with a semaphore"""
    
    def __init__(self, max_concurrent: int = MAX_CONCURRENT_BROWSERS):
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._max = max_concurrent
        self._active = 0
    
    @property
    def active_count(self) -> int:
        return self._active
    
    @property
    def available_slots(self) -> int:
        return self._max - self._active
    
    async def run_with_browser(self, filler_coroutine):
        """
        Execute a filler coroutine within a browser slot.
        Blocks if all slots are in use.
        """
        async with self._semaphore:
            self._active += 1
            try:
                return await filler_coroutine()
            finally:
                self._active -= 1

# Global browser pool instance
browser_pool = BrowserPool()
