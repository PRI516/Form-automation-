from pydantic import BaseModel, Field
from typing import Optional, Any
from enum import Enum


class JobStatus(str, Enum):
    QUEUED    = "queued"
    RUNNING   = "running"
    COMPLETED = "completed"
    FAILED    = "failed"


class ApplicationRequest(BaseModel):
    university: str = Field(..., description="University identifier e.g. 'greenwich'")
    application_data: dict = Field(..., description="Complete application payload")
    callback_url: Optional[str] = Field(None, description="Optional webhook URL")


class ApplicationResponse(BaseModel):
    job_id: str
    status: JobStatus
    message: str


class ScreenshotEntry(BaseModel):
    step: int
    label: str
    s3_url: str
    captured_at: Optional[str] = None


class LogEntry(BaseModel):
    level: str
    message: str
    logged_at: str


class JobStatusResponse(BaseModel):
    job_id: str
    university: str
    status: JobStatus
    result: Optional[str] = None
    error: Optional[str] = None
    screenshots: list[ScreenshotEntry] = []
    logs: list[LogEntry] = []
    created_at: Optional[str] = None
    completed_at: Optional[str] = None


class JobListResponse(BaseModel):
    job_id: str
    university: str
    status: JobStatus
    created_at: str
    completed_at: Optional[str] = None