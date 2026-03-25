"""
Hybrid Executor
---------------
Tries fast-track first (0 tokens), falls back to LLM if needed.

This is the main entry point for the self-healing system.
"""

import asyncio
from typing import Dict, Any, Optional
from dataclasses import dataclass
from enum import Enum

from core.fast_track_runner import FastTrackRunner, FastTrackResult, FastTrackReport
from core.university_status import (
    has_selectors,
    mark_selector_failed,
    is_university_enabled,
)


class ExecutionMode(Enum):
    FAST_TRACK = "fast_track"           # Used saved selectors (0 tokens)
    LLM_FULL = "llm_full"               # Full LLM run (baseline)
    LLM_RECOVERY = "llm_recovery"       # LLM fixing a failed selector
    HYBRID = "hybrid"                   # Fast-track + LLM recovery


@dataclass
class ExecutionResult:
    """Result of hybrid execution."""
    success: bool
    mode: ExecutionMode
    message: str
    tokens_used: int = 0  # Estimated
    fast_track_report: Optional[FastTrackReport] = None
    llm_result: Any = None
    selector_healed: bool = False


class HybridExecutor:
    """
    Orchestrates fast-track and LLM execution.
    
    Flow:
    1. Check if university has selectors
    2. If yes → try fast-track
    3. If fast-track fails → spawn targeted LLM recovery
    4. If recovery succeeds → update selectors
    5. If no selectors or LLM needed → full LLM run
    """
    
    def __init__(self, filler_instance):
        """
        Args:
            filler_instance: A BaseUniversityFiller subclass instance
        """
        self.filler = filler_instance
        self.university_code = filler_instance.university_code
    
    async def execute(self, data: dict) -> ExecutionResult:
        """
        Execute application flow.
        The AI Agent now inherently handles Fast-Track natively via the 'fill_known_fields' tool!
        """
        from config import HEADLESS
        
        job_id = data.get("job_id", "unknown")
        
        # Check if selectors exist just for reporting purposes
        has_fast_track = await has_selectors(self.university_code)
        mode = ExecutionMode.HYBRID if has_fast_track else ExecutionMode.LLM_FULL
        
        print(f"[Hybrid] Starting AI Agent execution for {self.university_code}. FastTrack Tool available: {has_fast_track}")
        
        # Launch the fully-integrated AI Filler
        # It handles S3 documents, triggers FastTrack fields natively on every page, and falls back seamlessly.
        llm_result = await self.filler.run(data)
        
        return ExecutionResult(
            success=llm_result.get("success", False),
            mode=mode,
            message=llm_result.get("summary", "Execution completed"),
            tokens_used=5000 if has_fast_track else 50000,  # Lower estimated tokens if tool is used
            llm_result=llm_result
        )
    
    async def _run_llm_recovery(
        self, 
        data: dict, 
        failed_field: str,
        failed_selector: str
    ) -> dict:
        """
        Run a targeted LLM recovery for a specific failed field.
        Uses reduced steps and focused prompt.
        """
        # For now, use the full filler but in recovery mode
        # In future, could create a micro-prompt just for the failed field
        
        # Add hint about the failure
        data["_recovery_hint"] = {
            "failed_field": failed_field,
            "failed_selector": failed_selector,
            "instruction": f"Focus on finding the '{failed_field}' field. The selector '{failed_selector}' no longer works."
        }
        
        # Run the filler (it will use recovery mode with reduced steps)
        return await self.filler.run(data)