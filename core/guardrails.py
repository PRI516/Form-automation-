"""
Guardrails for Browser Automation
---------------------------------
Prevents runaway LLM loops, enforces step limits,
and tracks progress to detect when agent is stuck.
"""

import asyncio
import time
from typing import Optional, Callable, Any
from dataclasses import dataclass, field
from enum import Enum


class TerminationReason(Enum):
    SUCCESS = "success"
    MAX_STEPS_EXCEEDED = "max_steps_exceeded"
    TIMEOUT = "timeout"
    NO_PROGRESS = "no_progress"
    URL_LOOP_DETECTED = "url_loop_detected"
    MANUAL_ABORT = "manual_abort"
    EXCEPTION = "exception"


@dataclass
class GuardrailConfig:
    """Configuration for guardrails."""
    max_steps: int = 50                    # Maximum LLM steps allowed
    max_recovery_steps: int = 10           # Max steps during self-healing recovery
    timeout_seconds: int = 300             # 5 minute total timeout
    step_timeout_seconds: int = 30         # Timeout per individual step
    max_same_url_steps: int = 8            # Max steps on same URL before flagging
    min_progress_steps: int = 5            # Check progress every N steps
    

@dataclass
class GuardrailState:
    """Tracks current state for guardrail checks."""
    step_count: int = 0
    start_time: float = field(default_factory=time.time)
    last_url: str = ""
    same_url_count: int = 0
    url_history: list = field(default_factory=list)
    last_progress_step: int = 0
    goals_completed: list = field(default_factory=list)
    is_recovery_mode: bool = False
    terminated: bool = False
    termination_reason: Optional[TerminationReason] = None
    termination_message: str = ""
    

class Guardrails:
    """
    Guardrails wrapper for browser automation.
    
    Usage:
        guardrails = Guardrails(config)
        
        async def on_step(state, output, step):
            should_continue = await guardrails.check_step(state, output, step)
            if not should_continue:
                raise guardrails.get_termination_error()
    """
    
    def __init__(self, config: GuardrailConfig = None):
        self.config = config or GuardrailConfig()
        self.state = GuardrailState()
        
    def reset(self, recovery_mode: bool = False):
        """Reset state for a new run."""
        self.state = GuardrailState()
        self.state.is_recovery_mode = recovery_mode
        self.state.start_time = time.time()
        
    def get_max_steps(self) -> int:
        """Get max steps based on current mode."""
        if self.state.is_recovery_mode:
            return self.config.max_recovery_steps
        return self.config.max_steps
    
    async def check_step(
        self, 
        browser_state: Any, 
        model_output: Any, 
        step_number: int,
        current_url: str = None
    ) -> bool:
        """
        Check if we should continue after this step.
        Returns True to continue, False to terminate.
        """
        self.state.step_count = step_number
        
        # ── CHECK 1: Max Steps ─────────────────────────────────────────────────
        max_steps = self.get_max_steps()
        if step_number >= max_steps:
            self._terminate(
                TerminationReason.MAX_STEPS_EXCEEDED,
                f"Exceeded maximum steps ({max_steps}). "
                f"{'Recovery mode active.' if self.state.is_recovery_mode else 'Agent may be stuck.'}"
            )
            return False
        
        # ── CHECK 2: Total Timeout ─────────────────────────────────────────────
        elapsed = time.time() - self.state.start_time
        if elapsed > self.config.timeout_seconds:
            self._terminate(
                TerminationReason.TIMEOUT,
                f"Total timeout exceeded ({self.config.timeout_seconds}s). Elapsed: {elapsed:.1f}s"
            )
            return False
        
        # ── CHECK 3: URL Loop Detection ────────────────────────────────────────
        if current_url:
            self.state.url_history.append(current_url)
            
            if current_url == self.state.last_url:
                self.state.same_url_count += 1
                
                if self.state.same_url_count >= self.config.max_same_url_steps:
                    self._terminate(
                        TerminationReason.URL_LOOP_DETECTED,
                        f"Agent stuck on same URL for {self.state.same_url_count} steps: {current_url[:100]}"
                    )
                    return False
            else:
                self.state.same_url_count = 1
                self.state.last_url = current_url
        
        # ── CHECK 4: Progress Check ────────────────────────────────────────────
        # Extract goal info from model output if available
        if model_output:
            next_goal = getattr(model_output, "next_goal", None)
            if next_goal:
                self.state.goals_completed.append(str(next_goal)[:100])
        
        return True
    
    def _terminate(self, reason: TerminationReason, message: str):
        """Mark as terminated with reason."""
        self.state.terminated = True
        self.state.termination_reason = reason
        self.state.termination_message = message
        print(f"[Guardrail] ⛔ TERMINATED: {reason.value} - {message}")
    
    def is_terminated(self) -> bool:
        """Check if guardrails have triggered termination."""
        return self.state.terminated
    
    def get_termination_error(self) -> Exception:
        """Get an exception to raise for termination."""
        return GuardrailTermination(
            reason=self.state.termination_reason,
            message=self.state.termination_message,
            step_count=self.state.step_count,
            elapsed_time=time.time() - self.state.start_time
        )
    
    def get_summary(self) -> dict:
        """Get summary of the guardrail state."""
        return {
            "step_count": self.state.step_count,
            "max_steps": self.get_max_steps(),
            "elapsed_seconds": round(time.time() - self.state.start_time, 1),
            "timeout_seconds": self.config.timeout_seconds,
            "terminated": self.state.terminated,
            "termination_reason": self.state.termination_reason.value if self.state.termination_reason else None,
            "termination_message": self.state.termination_message,
            "recovery_mode": self.state.is_recovery_mode,
            "unique_urls_visited": len(set(self.state.url_history)),
        }


class GuardrailTermination(Exception):
    """Exception raised when guardrails terminate execution."""
    
    def __init__(
        self, 
        reason: TerminationReason, 
        message: str, 
        step_count: int = 0,
        elapsed_time: float = 0
    ):
        self.reason = reason
        self.message = message
        self.step_count = step_count
        self.elapsed_time = elapsed_time
        super().__init__(f"[{reason.value}] {message}")
    
    def to_dict(self) -> dict:
        return {
            "reason": self.reason.value,
            "message": self.message,
            "step_count": self.step_count,
            "elapsed_time": round(self.elapsed_time, 1),
        }


# ══════════════════════════════════════════════════════════════════════════════
# HELPER: Create step callback with guardrails
# ══════════════════════════════════════════════════════════════════════════════

def create_guarded_step_callback(
    guardrails: Guardrails,
    job_id: str,
    db_log_func: Callable,
    get_current_url_func: Callable = None,
):
    """
    Create a step callback that enforces guardrails.
    
    Usage:
        guardrails = Guardrails()
        callback = create_guarded_step_callback(guardrails, job_id, db_log)
        agent = Agent(..., register_new_step_callback=callback)
    """
    async def guarded_callback(browser_state, model_output, n_steps):
        # Get current URL if function provided
        current_url = None
        if get_current_url_func:
            try:
                current_url = await get_current_url_func()
            except:
                pass
        
        # Check guardrails
        should_continue = await guardrails.check_step(
            browser_state, 
            model_output, 
            n_steps,
            current_url=current_url
        )
        
        if not should_continue:
            # Log termination
            summary = guardrails.get_summary()
            await db_log_func(
                job_id, 
                f"⛔ GUARDRAIL TRIGGERED: {summary['termination_reason']} at step {n_steps}",
                level="ERROR"
            )
            # Raise to stop the agent
            raise guardrails.get_termination_error()
        
        # Normal logging (condensed)
        if n_steps % 5 == 0:  # Log every 5 steps to reduce noise
            eval_result = getattr(model_output, "evaluation_previous_goal", "") or ""
            next_goal = getattr(model_output, "next_goal", "") or ""
            await db_log_func(
                job_id,
                f"Step {n_steps}/{guardrails.get_max_steps()} | Goal: {next_goal[:80]}"
            )
    
    return guarded_callback