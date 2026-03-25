"""
Webhook Dispatcher
------------------
Sends HTTP POST to both WEBHOOK_URL and NestJS when a job completes or fails.
Fire-and-forget: errors are logged but never fail the job.
"""

import json
import aiohttp
from datetime import datetime, timezone

from config import WEBHOOK_URL, NESTJS_BASE_URL


async def send_webhook(
    job_id: str,
    application_id: str | None,
    status: str,          # "success" or "failed"
    university: str,
    result_summary: str = None,
    error: str = None,
) -> None:
    """
    POST job result to the configured WEBHOOK_URL.
    Silently skips if WEBHOOK_URL is not set.
    """
    event = "job.completed" if status == "success" else "job.failed"
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "event": event,
        "job_id": job_id,
        "application_id": application_id,
        "status": status,
        "university": university,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    if not WEBHOOK_URL:
        return

    # try:
    #     async with aiohttp.ClientSession() as session:
    #         async with session.post(
    #             WEBHOOK_URL,
    #             json=payload,
    #             headers={"Content-Type": "application/json"},
    #             timeout=aiohttp.ClientTimeout(total=10),
    #         ) as resp:
    #             print(f"[Webhook] {event} sent for job {job_id} → HTTP {resp.status}")
    # except Exception as e:
    #     print(f"[Webhook] Failed to send for job {job_id}: {e}")

    async with aiohttp.ClientSession() as session:

        # ── 1. Original WEBHOOK_URL ───────────────────────────────────────────
        if WEBHOOK_URL:
            original_payload = {
                "event":          event,
                "job_id":         job_id,
                "application_id": application_id,
                "status":         status,
                "university":     university,
                "timestamp":      timestamp,
            }
            try:
                async with session.post(
                    WEBHOOK_URL,
                    json=original_payload,
                    headers={"Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    print(f"[Webhook] {event} sent for job_id={job_id} → HTTP {resp.status}")
            except Exception as e:
                print(f"[Webhook] WEBHOOK_URL failed for job_id={job_id}: {e}")
        else:
            print("[Webhook] WEBHOOK_URL not set — skipping")

        # ── 2. NestJS automation-response ─────────────────────────────────────
        if NESTJS_BASE_URL:
            nestjs_payload = {
                "job_id":         job_id,
                "status":         status,
                "result_summary": result_summary,
                "error":          error,
            }
            try:
                async with session.post(
                    f"{NESTJS_BASE_URL}/v1/api/aiAutomation/webhook/automation-response",
                    json=nestjs_payload,
                    headers={"Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    print(f"[Webhook] NestJS notified url= {NESTJS_BASE_URL}/v1/api/aiAutomation/webhook/automation-response nestjs_payload= {nestjs_payload}  job_id={job_id} status={status} → HTTP {resp.status}")
            except Exception as e:
                print(f"[Webhook] NestJS webhook failed for job_id={job_id}: {e}")
        else:
            print("[Webhook] NESTJS_BASE_URL not set — skipping NestJS notify")
