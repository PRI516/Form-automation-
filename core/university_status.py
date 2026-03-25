"""
University Status & Selector Management
---------------------------------------
Functions to check if a university is enabled,
mark it for maintenance, and manage selectors.
"""

from typing import Optional
from datetime import datetime
from core.database import get_pool


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# UNIVERSITY STATUS FUNCTIONS
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

async def is_university_enabled(university_code: str) -> bool:
    """Check if a university is enabled for processing."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT status FROM university_status WHERE university_code = %s",
                (university_code,)
            )
            row = await cur.fetchone()
            if not row:
                return True  # If not in table, assume enabled
            return row[0] == 'enabled'


async def get_university_status(university_code: str) -> Optional[dict]:
    """Get full status info for a university."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT university_code, status, last_success_at, last_failure_at,
                       failure_count, failure_reason, disabled_at, updated_at
                FROM university_status 
                WHERE university_code = %s
            """, (university_code,))
            row = await cur.fetchone()
            if not row:
                return None
            return {
                "university_code": row[0],
                "status": row[1],
                "last_success_at": row[2],
                "last_failure_at": row[3],
                "failure_count": row[4],
                "failure_reason": row[5],
                "disabled_at": row[6],
                "updated_at": row[7],
            }


async def mark_university_success(university_code: str):
    """Mark a university as successfully processed. Resets failure count."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                INSERT INTO university_status (university_code, status, last_success_at, failure_count)
                VALUES (%s, 'enabled', NOW(), 0)
                ON DUPLICATE KEY UPDATE 
                    status = 'enabled',
                    last_success_at = NOW(),
                    failure_count = 0,
                    failure_reason = NULL
            """, (university_code,))
    print(f"[Status]  {university_code} marked as successful")


async def mark_university_failure(university_code: str, reason: str, auto_disable_threshold: int = 3):
    """
    Record a failure. If failures exceed threshold, auto-disable the university.
    
    Args:
        university_code: The university identifier
        reason: Description of what failed
        auto_disable_threshold: Number of consecutive failures before auto-disable
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            # Increment failure count
            await cur.execute("""
                INSERT INTO university_status (university_code, last_failure_at, failure_count, failure_reason)
                VALUES (%s, NOW(), 1, %s)
                ON DUPLICATE KEY UPDATE 
                    last_failure_at = NOW(),
                    failure_count = failure_count + 1,
                    failure_reason = %s
            """, (university_code, reason, reason))
            
            # Check if we should auto-disable
            await cur.execute(
                "SELECT failure_count FROM university_status WHERE university_code = %s",
                (university_code,)
            )
            row = await cur.fetchone()
            
            if row and (row[0] or 0) >= auto_disable_threshold:
                await cur.execute("""
                    UPDATE university_status 
                    SET status = 'needs_maintenance', disabled_at = NOW()
                    WHERE university_code = %s
                """, (university_code,))
                print(f"[Status]  {university_code} AUTO-DISABLED after {row[0]} failures")
                return True  # Was disabled
            
    print(f"[Status]  {university_code} failure recorded: {reason[:50]}...")
    return False  # Not disabled yet


async def enable_university(university_code: str):
    """Manually re-enable a university after maintenance."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                UPDATE university_status 
                SET status = 'enabled', failure_count = 0, failure_reason = NULL, disabled_at = NULL
                WHERE university_code = %s
            """, (university_code,))
    print(f"[Status]  {university_code} manually re-enabled")


async def get_disabled_universities() -> list[dict]:
    """Get list of all universities needing maintenance."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT university_code, failure_count, failure_reason, disabled_at
                FROM university_status 
                WHERE status = 'needs_maintenance'
            """)
            rows = await cur.fetchall()
            return [
                {
                    "university_code": row[0],
                    "failure_count": row[1],
                    "failure_reason": row[2],
                    "disabled_at": row[3],
                }
                for row in rows
            ]


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# SELECTOR MANAGEMENT FUNCTIONS (For Phase 2)
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

async def save_selector(
    university_code: str,
    page_name: str,
    field_name: str,
    selector_value: str,
    selector_type: str = "css",
    action_type: str = "type"
) -> bool:
    """
    Save or update a selector for a field.
    Also records history if selector changed.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            # Check if selector exists and is different
            await cur.execute("""
                SELECT selector_value FROM university_selectors
                WHERE university_code = %s AND page_name = %s AND field_name = %s
            """, (university_code, page_name, field_name))
            existing = await cur.fetchone()
            
            old_selector = existing[0] if existing else None
            
            # Insert or update the selector
            await cur.execute("""
                INSERT INTO university_selectors 
                    (university_code, page_name, field_name, selector_type, selector_value, action_type, is_verified, success_count)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, 1)
                ON DUPLICATE KEY UPDATE 
                    selector_value = %s,
                    selector_type = %s,
                    action_type = %s,
                    is_verified = TRUE,
                    success_count = success_count + 1,
                    last_used_at = NOW()
            """, (
                university_code, page_name, field_name, selector_type, selector_value, action_type,
                selector_value, selector_type, action_type
            ))
            
            # Log selector changes to console only (selector_history table removed)
            if old_selector and old_selector != selector_value:
                print(f"[Selector] ~ {university_code}.{field_name} updated: {old_selector} -> {selector_value}")
                return True  # Changed
            elif not old_selector:
                print(f"[Selector] + {university_code}.{field_name} saved: {selector_value}")
                
    return False  # Not changed (or new)


async def get_selectors(university_code: str, page_name: str = None) -> list[dict]:
    """
    Get all selectors for a university, optionally filtered by page.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            if page_name:
                await cur.execute("""
                    SELECT page_name, field_name, selector_type, selector_value, action_type, is_verified
                    FROM university_selectors
                    WHERE university_code = %s AND page_name = %s
                    ORDER BY id
                """, (university_code, page_name))
            else:
                await cur.execute("""
                    SELECT page_name, field_name, selector_type, selector_value, action_type, is_verified
                    FROM university_selectors
                    WHERE university_code = %s
                    ORDER BY page_name, id
                """, (university_code,))
            
            rows = await cur.fetchall()
            return [
                {
                    "page_name": row[0],
                    "field_name": row[1],
                    "selector_type": row[2],
                    "selector_value": row[3],
                    "action_type": row[4],
                    "is_verified": bool(row[5]),
                }
                for row in rows
            ]


async def get_selector(university_code: str, page_name: str, field_name: str) -> Optional[dict]:
    """Get a specific selector for a field."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT selector_type, selector_value, action_type, is_verified
                FROM university_selectors
                WHERE university_code = %s AND page_name = %s AND field_name = %s
            """, (university_code, page_name, field_name))
            row = await cur.fetchone()
            if not row:
                return None
            return {
                "selector_type": row[0],
                "selector_value": row[1],
                "action_type": row[2],
                "is_verified": bool(row[3]),
            }


async def mark_selector_failed(university_code: str, page_name: str, field_name: str):
    """Increment failure count for a selector."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                UPDATE university_selectors 
                SET failure_count = failure_count + 1, is_verified = FALSE
                WHERE university_code = %s AND page_name = %s AND field_name = %s
            """, (university_code, page_name, field_name))


async def has_selectors(university_code: str) -> bool:
    """Check if a university has any saved selectors (for fast-track eligibility)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT COUNT(*) FROM university_selectors
                WHERE university_code = %s AND is_verified = TRUE
            """, (university_code,))
            row = await cur.fetchone()
            return row[0] > 0 if row else False
