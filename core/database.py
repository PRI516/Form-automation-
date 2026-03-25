"""
MySQL Database Layer
--------------------
Handles all DB operations for job tracking.

Design:
  - ONE row per job in the `jobs` table.
  - Screenshots stored as a JSON array in `screenshots_json` column.
  - Logs stored as a JSON array in `logs_json` column.
  - No separate job_screenshots / job_logs table writes.
"""

import json
import aiomysql
from datetime import datetime
from typing import Optional

from config import (
    MYSQL_HOST, MYSQL_PORT, MYSQL_USER,
    MYSQL_PASSWORD, MYSQL_DB
)


# ── CONNECTION POOL ────────────────────────────────────────────────────────────

_pool: Optional[aiomysql.Pool] = None


async def get_pool() -> aiomysql.Pool:
    global _pool
    if _pool is None:
        _pool = await aiomysql.create_pool(
            host=MYSQL_HOST,
            port=MYSQL_PORT,
            user=MYSQL_USER,
            password=MYSQL_PASSWORD,
            db=MYSQL_DB,
            autocommit=True,
            minsize=2,
            maxsize=10,
            charset="utf8mb4",
            # PERMANENT FIX FOR "Lock wait timeout exceeded":
            # If the Python process dies via Ctrl+C, the TCP socket won't send a ROLLBACK.
            # MySQL will keep the transaction and lock alive for 8 hours by default!
            # These flags force MySQL to instantly drop any connection (and release locks) 
            # if the worker stays completely silent for 15 seconds.
            program_name="ApplyStackWorker",
            connect_timeout=10,
            init_command="SET SESSION wait_timeout=15, interactive_timeout=15, innodb_lock_wait_timeout=5;"
        )
        print(f"[DB] Connected to MySQL at {MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}")
    return _pool


async def close_pool():
    global _pool
    if _pool:
        _pool.close()
        await _pool.wait_closed()
        _pool = None
        print("[DB] Connection pool closed")


# ── SCHEMA INIT ───────────────────────────────────────────────────────────────

async def init_schema():
    """Create jobs, job_screenshots, and job_logs tables."""
    import warnings
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')

                # Main jobs table
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS jobs (
                        job_id           VARCHAR(36)  PRIMARY KEY,
                        university       VARCHAR(100) NOT NULL,
                        status           VARCHAR(20)  NOT NULL DEFAULT 'queued',
                        payload          LONGTEXT,
                        applicationid    VARCHAR(255) DEFAULT NULL,
                        result_summary   TEXT,
                        error            TEXT,
                        screenshots_json LONGTEXT,
                        logs_json        LONGTEXT,
                        created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                                      ON UPDATE CURRENT_TIMESTAMP,
                        completed_at     DATETIME
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """)
    
                # Add machine_id column if it doesn't exist
                try:
                    await cur.execute("ALTER TABLE jobs ADD COLUMN machine_id VARCHAR(100) DEFAULT NULL;")
                except Exception:
                    pass

                # Add applicationid column if it doesn't exist
                try:
                    await cur.execute("ALTER TABLE jobs ADD COLUMN applicationid VARCHAR(255) DEFAULT NULL;")
                except Exception:
                    pass
    
    
                # Job Screenshots Table
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS job_screenshots (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        job_id VARCHAR(36) NOT NULL,
                        step INT,
                        label VARCHAR(255),
                        s3_url TEXT,
                        captured_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        INDEX idx_job_id (job_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """)
    
                # Job Logs Table
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS job_logs (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        job_id VARCHAR(36) NOT NULL,
                        level VARCHAR(50),
                        message TEXT,
                        logged_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        INDEX idx_job_id (job_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """)

    print("[DB] Schema ready (jobs, job_screenshots, job_logs)")


async def claim_next_job(machine_id: str = None) -> Optional[dict]:
    """
    Find the oldest 'queued' job for the given machine_id, mark it as 'running', and return it.
    Uses transaction + FOR UPDATE SKIP LOCKED to prevent race conditions.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.begin()
        try:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                # 1. Find oldest queued job & lock it
                await cur.execute("""
                    SELECT job_id, university, payload, applicationid 
                    FROM jobs 
                    WHERE status = 'queued' AND (machine_id = %s OR machine_id IS NULL)
                    ORDER BY created_at ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                """, (machine_id,))
                job = await cur.fetchone()
                
                if not job:
                    await conn.commit()
                    return None
                
                # 2. Mark as running immediately
                await cur.execute("""
                    UPDATE jobs 
                    SET status = 'running', updated_at = NOW() 
                    WHERE job_id = %s
                """, (job["job_id"],))
                
                # 3. Insert specific start log
                await cur.execute("""
                    INSERT INTO job_logs (job_id, level, message, logged_at)
                    VALUES (%s, 'INFO', 'Job claimed by worker', NOW())
                """, (job["job_id"],))

            await conn.commit()
            return job
            
        except Exception as e:
            await conn.rollback()
            print(f"[DB] Error claiming job: {e}")
            return None

# async def create_job(job_id: str, university: str, payload: dict, machine_id: str = None, applicationid: str = None):
#     """Insert a new job row."""
#     pool = await get_pool()
#     async with pool.acquire() as conn:
#         async with conn.cursor() as cur:
#             await cur.execute("""

#                 INSERT INTO jobs
#                     (job_id, university, status, payload, machine_id, applicationid)
#                 VALUES (%s, %s, 'queued', %s, %s, %s)
#             """, (job_id, university, json.dumps(payload), machine_id, applicationid))
#             await conn.commit()

async def create_job(
    job_id: str,
    university: str,
    payload: dict,
    machine_id: str = None,
    applicationid: str = None,
    studentid: str = None,
    intake: str = None,
    studentName: str = None,
    courseType: str = None,
    courseName: str = None,
    universityName: str = None
):
    """Insert a new job row."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                INSERT INTO jobs
                    (job_id, applicationid, studentid, studentName, intake, university, courseType, courseName, universityName, status, payload, result_summary, error, screenshots_json, logs_json, created_at, updated_at, completed_at, machine_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', %s, %s, %s, %s, %s, NOW(), NOW(), %s, %s)
            """, (job_id,
                applicationid,
                studentid,
                studentName,
                intake,
                university,
                courseType,
                courseName,
                universityName,
                json.dumps(payload),
                None,                 # result_summary
                None,                 # error
                None,                 # screenshots_json
                None,                 # logs_json
                None,                 # completed_at
                machine_id
            ))
            await conn.commit()

async def update_job_status(job_id: str, status: str, result_summary: str = None, error: str = None):
    """Update job status, result, and error."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            completed_at = datetime.utcnow() if status in ("completed", "failed") else None
            await cur.execute("""
                UPDATE jobs
                SET status = %s,
                    result_summary = %s,
                    error = %s,
                    completed_at = %s
                WHERE job_id = %s
            """, (status, result_summary, error, completed_at, job_id))
            await conn.commit()


async def fail_stale_jobs(machine_id: str = None) -> int:
    """Mark any jobs stuck in 'running' state as 'failed' on server startup."""
    # If the job is closed in the middle (server crash/kill), the status remains 'running'
    # until the server restarts and this function runs.
    pool = await get_pool()
    count = 0

    async with pool.acquire() as conn:
        await conn.begin()
        try:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                if machine_id:
                    await cur.execute("SELECT job_id FROM jobs WHERE status = 'running' AND machine_id = %s", (machine_id,))
                else:
                    await cur.execute("SELECT job_id FROM jobs WHERE status = 'running'")
                stale_jobs = await cur.fetchall()

                if not stale_jobs:
                    await conn.commit()
                    return 0

                for job in stale_jobs:
                    jid = job["job_id"]
                    await cur.execute("""
                        UPDATE jobs
                        SET status = 'failed',
                            error = 'Job interrupted by server restart',
                            completed_at = NOW()
                        WHERE job_id = %s
                    """, (jid,))
                    await cur.execute("""
                        INSERT INTO job_logs (job_id, level, message, logged_at)
                        VALUES (%s, %s, %s, NOW())
                    """, (jid, "ERROR", "Job terminated unexpectedly due to server restart"))
                    count += 1
            await conn.commit()
        except:
            await conn.rollback()
            raise

    return count


async def get_job(job_id: str) -> Optional[dict]:
    """Fetch a single job. Screenshots and logs parsed from JSON columns."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute("SELECT * FROM jobs WHERE job_id = %s", (job_id,))
            job = await cur.fetchone()
            if not job:
                return None

            # Fetch screenshots
            await cur.execute("""
                SELECT step, label, s3_url, captured_at 
                FROM job_screenshots 
                WHERE job_id = %s 
                ORDER BY id ASC
            """, (job_id,))
            job["screenshots"] = await cur.fetchall()

            # Fetch logs
            await cur.execute("""
                SELECT level, message, logged_at 
                FROM job_logs 
                WHERE job_id = %s 
                ORDER BY id ASC
            """, (job_id,))
            job["logs"] = await cur.fetchall()

            return job


async def list_jobs(university: str = None, status: str = None, limit: int = 50) -> list[dict]:
    """List recent jobs with optional filters."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            conditions, params = [], []

            if university:
                conditions.append("university = %s")
                params.append(university)
            if status:
                conditions.append("status = %s")
                params.append(status)

            where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
            params.append(limit)

            await cur.execute(f"""
                SELECT job_id, university, status, result_summary,
                       error, created_at, updated_at, completed_at
                FROM jobs
                {where}
                ORDER BY created_at DESC
                LIMIT %s
            """, params)

            return list(await cur.fetchall())


# ── INTERNAL HELPERS ──────────────────────────────────────────────────────────

async def save_screenshot(job_id: str, step: int, label: str, s3_url: str):
    """Insert into job_screenshots table."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                INSERT INTO job_screenshots (job_id, step, label, s3_url, captured_at)
                VALUES (%s, %s, %s, %s, NOW())
            """, (job_id, step, label, s3_url))
            await conn.commit()
            # print(f"[DB] Screenshot saved for {job_id}: {label}")


import re
_emoji_pattern = re.compile(r'[\U00010000-\U0010ffff]', flags=re.UNICODE)

async def log(job_id: str, message: str, level: str = "INFO"):
    """Insert into job_logs table."""
    pool = await get_pool()
    safe_message = _emoji_pattern.sub('', message) if message else ""
    async with pool.acquire() as conn:
        try:
            async with conn.cursor() as cur:
                await cur.execute("""
                    INSERT INTO job_logs (job_id, level, message, logged_at)
                    VALUES (%s, %s, %s, NOW())
                """, (job_id, level, safe_message))
                await conn.commit()
                # print(f"[DB] Log saved for {job_id}: {message[:20]}...")
        except Exception as e:
            # We must swallow the exception here; we cannot crash the main event loop because of a logging failure!
            pass
