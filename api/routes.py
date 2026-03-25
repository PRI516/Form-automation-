"""
API Routes
----------
POST /api/v1/applications/submit  → validate → save to MySQL → push to SQS
GET  /api/v1/applications/{id}    → fetch job + screenshots + logs from MySQL
GET  /api/v1/applications         → list jobs with optional filters
"""

import json
import uuid
import json
import uuid
import asyncio
from fastapi import APIRouter, HTTPException, Request, Query, BackgroundTasks
from typing import Optional

from api.models import ApplicationResponse, JobStatus, JobStatusResponse, JobListResponse
from core.database import create_job, get_job, list_jobs, update_job_status, save_screenshot, log as db_log
from core.dispatcher import dispatch_application
from core.browser_pool import browser_pool
from core.webhook import send_webhook
from core.university_status import (
    is_university_enabled,
    get_university_status,
    mark_university_success,
    mark_university_failure,
    get_disabled_universities,
)
from config import SUPPORTED_UNIVERSITIES, MACHINE_ID

router = APIRouter()


# ── BACKGROUND PROCESSOR ──────────────────────────────────────────────────────

async def process_job_background(job_id: str, university: str, application_data: dict, application_id: str = None):
    """
    Process the application in the background (no SQS).
    Now with success/failure tracking for self-healing.
    """
    print(f"\n[Background] Processing job {job_id} -> {university}")
    
    # ── Mark RUNNING ──────────────────────────────────────────────────────────
    await update_job_status(job_id, "running")
    await db_log(job_id, f"Job started for {university}")

    try:
        # Inject job_id for screenshots
        application_data["job_id"] = job_id
        
        # Execute filler
        result = await browser_pool.run_with_browser(
            lambda: dispatch_application(university, application_data)
        )

        success = result.get("success", False)
        summary = result.get("summary", "No summary")
        screenshots = result.get("screenshots", [])

        # ── SAVE SCREENSHOTS ──────────────────────────────────────────────────
        for shot in screenshots:
            await save_screenshot(
                job_id=job_id,
                step=shot["step"],
                label=shot["label"],
                s3_url=shot["s3_url"],
            )
            await db_log(job_id, f"Screenshot captured: [{shot['label']}] {shot['s3_url']}")

        # ══════════════════════════════════════════════════════════════════════
        # GUARDRAIL: Track success/failure for auto-disable
        # ══════════════════════════════════════════════════════════════════════
        if success:
            await update_job_status(job_id, "completed", result_summary=summary)
            await db_log(job_id, f"Job completed successfully: {summary}")
            
            #  Mark university as healthy
            await mark_university_success(university)
            
            # Fire webhook
            await send_webhook(job_id=job_id, application_id=application_id, status="success", university=university, result_summary=summary, error=None)
            
            print(f"[Background] Job {job_id} COMPLETED")
        else:
            await update_job_status(job_id, "failed", error=summary)
            await db_log(job_id, f"Job failed: {summary}", level="ERROR")
            
            #  Record failure - may auto-disable if threshold reached
            was_disabled = await mark_university_failure(
                university, 
                reason=summary[:500],  # Truncate long errors
                auto_disable_threshold=3  # Disable after 3 consecutive failures
            )
            
            if was_disabled:
                await db_log(job_id, f" University {university} has been AUTO-DISABLED due to repeated failures", level="ERROR")

            # Fire webhook
            await send_webhook(job_id=job_id, application_id=application_id, status="failed", university=university, result_summary=None, error=summary)
            
            print(f"[Background] Job {job_id} FAILED: {summary}")
        # ══════════════════════════════════════════════════════════════════════

    except Exception as e:
        error_msg = str(e)
        await update_job_status(job_id, "failed", error=error_msg)
        await db_log(job_id, f"Exception: {error_msg}", level="ERROR")
        
        #  Record exception as failure
        was_disabled = await mark_university_failure(
            university,
            reason=f"Exception: {error_msg[:400]}",
            auto_disable_threshold=3
        )
        
        if was_disabled:
            await db_log(job_id, f" University {university} has been AUTO-DISABLED due to repeated failures", level="ERROR")

        # Fire webhook
        await send_webhook(job_id=job_id, application_id=application_id, status="failed", university=university, result_summary=None, error=error_msg)
        
        print(f"[Background] Job {job_id} EXCEPTION: {error_msg}")
        import traceback
        traceback.print_exc()


# ── SUBMIT ────────────────────────────────────────────────────────────────────

@router.post("/applications/submit", response_model=ApplicationResponse)
async def submit_application(
    request: Request,
    background_tasks: BackgroundTasks,
    university: Optional[str] = Query(None),
):
    """
    Submit a university application.
    Processing starts immediately in the background.
    """
    body = await request.json()

    if "university" in body and "application_data" in body:
        uni = body["university"]
        app_data = body["application_data"]
        intake = body.get("intake", "")
        studentName = body.get("studentName", "")
        courseType = body.get("courseType", "")
        courseName = body.get("courseName", "")
        universityName = body.get("universityName", "")
        studentid = body.get("studentid", "")
    else:
        uni = university or body.get("form_metadata", {}).get("university", "").lower().replace("university of ", "")
        app_data = body
        intake = body.get("intake", "")
        studentName = body.get("studentName", "")
        courseType = body.get("courseType", "")
        courseName = body.get("courseName", "")
        universityName = body.get("universityName", "")
        studentid = body.get("studentid", "")

    uni = uni.lower().strip()

    if uni not in SUPPORTED_UNIVERSITIES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported university: '{uni}'. Supported: {SUPPORTED_UNIVERSITIES}"
        )

    # ═══════════════════════════════════════════════════════════════════════
    # GUARDRAIL: Check if university is enabled before accepting job
    # ═══════════════════════════════════════════════════════════════════════
    if not await is_university_enabled(uni):
        status_info = await get_university_status(uni)
        raise HTTPException(
            status_code=503,
            detail={
                "error": f"University '{uni}' is temporarily disabled",
                "reason": status_info.get("failure_reason") if status_info else "Unknown",
                "disabled_at": str(status_info.get("disabled_at")) if status_info else None,
                "message": "This university requires maintenance. Please try again later or contact support."
            }
        )
    # ═══════════════════════════════════════════════════════════════════════

    job_id = str(uuid.uuid4())
    applicationid = body.get("applicationid")

    # ── SAVE TO MYSQL ─────────────────────────────────────────────────────────
    await create_job(
        job_id=job_id,
        university=uni,
        payload=app_data,
        machine_id=MACHINE_ID,
        applicationid=applicationid,
        intake=intake,
        studentName=studentName,
        courseType=courseType,
        courseName=courseName,
        universityName=universityName,
        studentid=studentid
    )

    # ── START BACKGROUND JOB ── add this line
    background_tasks.add_task(process_job_background, job_id, uni, app_data, applicationid)

    print(f"[API] Job {job_id} queued for worker")

    return ApplicationResponse(
        job_id=job_id,
        status=JobStatus.QUEUED,
        message=f"Application queued for {uni} (Worker will process)",
    )


# ── STATUS ────────────────────────────────────────────────────────────────────

@router.get("/applications/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str):
    """Get status, logs, and screenshots for a submitted application."""
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    # Screenshots and logs already parsed from JSON by get_job()
    # Fields are plain strings (no datetime objects to convert)
    logs = [
        {
            "level":     entry.get("level", "INFO"),
            "message":   entry.get("message", ""),
            "logged_at": str(entry["logged_at"]) if entry.get("logged_at") else None,
        }
        for entry in job.get("logs", [])
    ]

    screenshots = [
        {
            "step":        entry.get("step"),
            "label":       entry.get("label"),
            "s3_url":      entry.get("s3_url"),
            "captured_at": str(entry["captured_at"]) if entry.get("captured_at") else None,
        }
        for entry in job.get("screenshots", [])
    ]

    return JobStatusResponse(
        job_id=job["job_id"],
        university=job["university"],
        status=job["status"],
        result=job.get("result_summary"),
        error=job.get("error"),
        screenshots=screenshots,
        logs=logs,
        created_at=str(job["created_at"]),
        completed_at=str(job["completed_at"]) if job.get("completed_at") else None,
    )


# ── LIST JOBS ─────────────────────────────────────────────────────────────────

@router.get("/applications", response_model=list[JobListResponse])
async def list_applications(
    university: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """List recent jobs with optional filters."""
    jobs = await list_jobs(university=university, status=status, limit=limit)
    return [
        JobListResponse(
            job_id=j["job_id"],
            university=j["university"],
            status=j["status"],
            created_at=str(j["created_at"]),
            completed_at=str(j["completed_at"]) if j.get("completed_at") else None,
        )
        for j in jobs
    ]
    # ══════════════════════════════════════════════════════════════════════════════
# MAINTENANCE & MONITORING ENDPOINTS
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/universities/status")
async def list_university_status():
    """Get status of all universities."""
    from core.university_status import get_university_status
    
    statuses = []
    for uni in SUPPORTED_UNIVERSITIES:
        status = await get_university_status(uni)
        if status:
            statuses.append(status)
        else:
            statuses.append({
                "university_code": uni,
                "status": "enabled",
                "failure_count": 0,
            })
    return statuses


@router.get("/universities/disabled")
async def list_disabled_universities():
    """Get list of universities that need maintenance."""
    disabled = await get_disabled_universities()
    return {
        "count": len(disabled),
        "universities": disabled,
        "message": "These universities have been auto-disabled due to repeated failures. Manual review required."
    }


@router.post("/universities/{university_code}/enable")
async def enable_university_endpoint(university_code: str):
    """Manually re-enable a university after fixing issues."""
    from core.university_status import enable_university
    
    if university_code not in SUPPORTED_UNIVERSITIES:
        raise HTTPException(status_code=404, detail=f"Unknown university: {university_code}")
    
    await enable_university(university_code)
    return {
        "success": True,
        "message": f"University '{university_code}' has been re-enabled",
    }


@router.post("/universities/{university_code}/disable")
async def disable_university_endpoint(university_code: str, reason: str = Query("Manual disable")):
    """Manually disable a university for maintenance."""
    from core.university_status import mark_university_failure
    
    if university_code not in SUPPORTED_UNIVERSITIES:
        raise HTTPException(status_code=404, detail=f"Unknown university: {university_code}")
    
    # Force disable by setting high failure count
    await mark_university_failure(university_code, reason=reason, auto_disable_threshold=1)
    return {
        "success": True,
        "message": f"University '{university_code}' has been disabled",
        "reason": reason,
    }
# ══════════════════════════════════════════════════════════════════════════════
# SELECTOR & FAST-TRACK MONITORING ENDPOINTS
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/selectors/{university_code}")
async def get_university_selectors(university_code: str):
    """Get all saved selectors for a university."""
    from core.university_status import get_selectors, has_selectors
    
    if university_code not in SUPPORTED_UNIVERSITIES:
        raise HTTPException(status_code=404, detail=f"Unknown university: {university_code}")
    
    has = await has_selectors(university_code)
    selectors = await get_selectors(university_code)
    
    return {
        "university": university_code,
        "fast_track_ready": has,
        "selector_count": len(selectors),
        "selectors": selectors
    }


@router.delete("/selectors/{university_code}")
async def clear_university_selectors(university_code: str):
    """Clear all selectors for a university (force re-learning)."""
    from core.database import get_pool
    
    if university_code not in SUPPORTED_UNIVERSITIES:
        raise HTTPException(status_code=404, detail=f"Unknown university: {university_code}")
    
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM university_selectors WHERE university_code = %s",
                (university_code,)
            )
            deleted = cur.rowcount
    
    return {
        "success": True,
        "message": f"Cleared {deleted} selectors for {university_code}",
        "university": university_code
    }


@router.get("/selectors/stats/overview")
async def get_selector_stats():
    """Get selector statistics for all universities."""
    from core.database import get_pool
    
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT 
                    university_code,
                    COUNT(*) as total_selectors,
                    SUM(CASE WHEN is_verified = 1 THEN 1 ELSE 0 END) as verified,
                    SUM(success_count) as total_successes,
                    SUM(failure_count) as total_failures
                FROM university_selectors
                GROUP BY university_code
            """)
            rows = await cur.fetchall()
    
    stats = []
    for row in rows:
        stats.append({
            "university": row[0],
            "total_selectors": row[1],
            "verified": row[2],
            "success_count": row[3],
            "failure_count": row[4],
            "fast_track_ready": row[2] >= 5,  # Need at least 5 verified selectors
        })
    
    # Add universities with no selectors
    universities_with_selectors = {s["university"] for s in stats}
    for uni in SUPPORTED_UNIVERSITIES:
        if uni not in universities_with_selectors:
            stats.append({
                "university": uni,
                "total_selectors": 0,
                "verified": 0,
                "success_count": 0,
                "failure_count": 0,
                "fast_track_ready": False,
            })
    
    return {
        "total_universities": len(SUPPORTED_UNIVERSITIES),
        "fast_track_ready_count": sum(1 for s in stats if s["fast_track_ready"]),
        "universities": sorted(stats, key=lambda x: x["university"])
    }


@router.get("/executions/stats")
async def get_execution_stats():
    """Get execution mode statistics from recent jobs."""
    from core.database import get_pool
    
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            # Get recent job results with execution mode (if logged)
            await cur.execute("""
                SELECT 
                    university,
                    status,
                    COUNT(*) as count
                FROM jobs
                WHERE created_at > DATE_SUB(NOW(), INTERVAL 7 DAY)
                GROUP BY university, status
            """)
            rows = await cur.fetchall()
    
    stats = {}
    for row in rows:
        uni = row[0]
        if uni not in stats:
            stats[uni] = {"completed": 0, "failed": 0, "total": 0}
        
        stats[uni]["total"] += row[2]
        if row[1] == "completed":
            stats[uni]["completed"] = row[2]
        elif row[1] == "failed":
            stats[uni]["failed"] = row[2]
    
    return {
        "period": "last_7_days",
        "universities": stats
    }


# ── CHROME RECORDER IMPORT ────────────────────────────────────────────────────

def _parse_chrome_recording(recording: dict, field_mappings: dict) -> list[dict]:
    """
    Parse a Chrome DevTools Recorder JSON export and extract field selectors.

    field_mappings: { "step_index": {"field_name": "first_name", "page_name": "page_1"} }
                   OR { "selector_value": {"field_name": "first_name", "page_name": "page_1"} }
    """
    results = []
    steps = recording.get("steps", [])

    for i, step in enumerate(steps):
        step_type = step.get("type", "")
        selectors  = step.get("selectors", [])
        value      = step.get("value", "")

        # Only care about change (typing) and click (buttons/dropdowns)
        if step_type not in ("change", "click", "keyDown"):
            continue

        # Pick the best selector: prefer css id, then name attr, then first
        best_selector = None
        selector_type = "css"
        for sel_group in selectors:
            for sel in (sel_group if isinstance(sel_group, list) else [sel_group]):
                sel = str(sel).strip()
                if sel.startswith("aria/"):
                    best_selector = sel
                    selector_type = "aria"
                    break
                if sel.startswith("#") or "name=" in sel or "id=" in sel:
                    best_selector = sel
                    selector_type = "css"
                    break
            if best_selector:
                break
        if not best_selector and selectors:
            first = selectors[0]
            best_selector = str(first[0] if isinstance(first, list) else first).strip()

        if not best_selector:
            continue

        action_type = "type" if step_type == "change" else "click"

        # Try to resolve field_name from explicit mappings first
        step_key   = str(i)
        field_info = (
            field_mappings.get(step_key)
            or field_mappings.get(best_selector)
            or {}
        )

        field_name = field_info.get("field_name") or _auto_detect_field_name(best_selector, value)
        page_name  = field_info.get("page_name", "page_1")

        # Skip steps with no name, or names that are clearly UI noise
        if not field_name or _is_junk_field_name(field_name):
            continue

        results.append({
            "step_index":     i,
            "field_name":     field_name,
            "page_name":      page_name,
            "selector_value": best_selector,
            "selector_type":  selector_type,
            "action_type":    action_type,
            "value_sample":   str(value)[:80] if value else "",
        })

    return results


# Field names that are UI noise — navigation, generic popover elements, option labels
_JUNK_FIELD_NAMES = {
    "search", "next", "back", "submit", "yes", "no", "accept", "cancel",
    "continue", "save", "ok", "close", "done", "previous",
}

# Patterns that indicate a junk auto-detected name
def _is_junk_field_name(name: str) -> bool:
    import re
    if not name:
        return True
    # Blocklist exact matches
    if name.lower() in _JUNK_FIELD_NAMES:
        return True
    # Names that came from block IDs (block_xxx, block__xxx)
    if re.match(r'^block_', name):
        return True
    # Names with role= attribute noise
    if 'role=' in name or 'role%' in name:
        return True
    # Skip partial-typing intermediates: field_name already exists in results
    # (handled by upsert — not filtered here, DB wins on last write)
    return False


def _auto_detect_field_name(selector: str, value: str) -> str | None:
    """
    Heuristic: try to derive a field_name from the selector string itself.
    e.g.  input[name='firstName']  →  first_name
          #studentEmail             →  student_email
          aria/First Name           →  first_name
    """
    import re

    # aria/Label Name → label_name
    if selector.startswith("aria/"):
        label = selector[5:].strip()
        name = re.sub(r'\s+', '_', label).lower()
        # Strip special chars that came from aria labels like "No[role=option]"
        name = re.sub(r'[\[\]"\'=@%]', '', name)
        return name

    # Extract name="..." or id="..."
    m = re.search(r'(?:name|id)=["\']?([A-Za-z0-9_\-]+)', selector)
    if m:
        raw = m.group(1)
        # camelCase → snake_case
        s1 = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', raw)
        s2 = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s1).lower()
        return re.sub(r'[-\s]+', '_', s2)

    return None


@router.post("/selectors/import-recording/{university_code}")
async def import_chrome_recording(university_code: str, request: Request):
    """
    Import a Chrome DevTools Recorder JSON export.

    Does TWO things in one call:
      1. Saves selectors to the database (for FastTrack/selector healing).
      2. Auto-generates universities/<university_code>/ with:
           - prompts.py     (AI agent prompt)
           - filler.py      (BaseUniversityFiller subclass)
           - payload_schema.json  (blank payload template)
           - __init__.py

    Body (JSON):
    {
        "recording": { ...Chrome Recorder export... },
        "field_mappings": {           ← OPTIONAL: override auto-detection
            "3":  {"field_name": "first_name",  "page_name": "page_1"},
            "5":  {"field_name": "last_name",   "page_name": "page_1"}
        },
        "university_display_name": "Dublin International",   ← OPTIONAL
        "form_url": "https://...",                           ← OPTIONAL override
        "overwrite": false                                   ← OPTIONAL, default false
    }

    Example curl:
    curl -X POST http://localhost:8007/api/v1/selectors/import-recording/dublin \\
         -H "Content-Type: application/json" \\
         -d '{
               "recording": <paste_recording_json_here>,
               "university_display_name": "Dublin International University"
             }'
    """
    from core.university_status import save_selector
    from core.university_codegen import scaffold_university

    body = await request.json()
    recording             = body.get("recording", {})
    field_mappings        = body.get("field_mappings", {})
    university_display    = body.get("university_display_name", "")
    form_url_override     = body.get("form_url", "")
    overwrite             = bool(body.get("overwrite", False))

    if not recording or "steps" not in recording:
        raise HTTPException(
            status_code=400,
            detail="Body must contain a 'recording' key with a Chrome Recorder export (must have 'steps')"
        )

    # ── 1. SAVE SELECTORS TO DB ───────────────────────────────────────────────
    parsed = _parse_chrome_recording(recording, field_mappings)
    saved, skipped = [], []
    for item in (parsed or []):
        try:
            await save_selector(
                university_code=university_code,
                page_name=item["page_name"],
                field_name=item["field_name"],
                selector_value=item["selector_value"],
                selector_type=item["selector_type"],
                action_type=item["action_type"],
            )
            saved.append(item["field_name"])
        except Exception as e:
            skipped.append({"field_name": item["field_name"], "reason": str(e)})

    # ── 2. SCAFFOLD UNIVERSITY FOLDER ─────────────────────────────────────────
    scaffold_result = {}
    try:
        scaffold_result = scaffold_university(
            university_code=university_code,
            recording=recording,
            form_url=form_url_override or None,
            university_display_name=university_display or None,
            overwrite=overwrite,
        )
    except Exception as e:
        scaffold_result = {"error": str(e), "created": False}

    return {
        "success":          True,
        "university":       university_code,
        # ── selector DB results ──
        "selectors_saved":  len(saved),
        "selectors_skipped": len(skipped),
        "fields":           saved,
        "skipped_detail":   skipped,
        # ── generated files ──
        "scaffold":         scaffold_result,
    }
