"""
Enhanced Selector Extractor
---------------------------
Uses JavaScript injection to capture real CSS selectors
after each LLM action.
"""

import asyncio
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field
from datetime import datetime

from core.js_selector_capture import (
    capture_focused_element_selector,
    capture_last_clicked_selector,
    install_click_tracker,
    build_best_selector,
    infer_field_name_from_capture,
)


@dataclass
class CapturedSelector:
    """A selector captured via JS injection."""
    field_name: str
    selector_value: str
    selector_type: str  # id, name, css, xpath
    action_type: str    # type, click, select
    page_url: str
    typed_value: str = None  # What was typed (for context)
    step_number: int = 0
    raw_capture: dict = None


@dataclass
class EnhancedExtractionSession:
    """Tracks captured selectors during a run."""
    university_code: str
    job_id: str
    captures: List[CapturedSelector] = field(default_factory=list)
    current_url: str = ""
    pages_seen: set = field(default_factory=set)
    started_at: datetime = field(default_factory=datetime.utcnow)


class EnhancedSelectorExtractor:
    """
    Captures real CSS selectors by injecting JavaScript after LLM actions.
    
    Usage:
        extractor = EnhancedSelectorExtractor("wtsd", job_id, browser)
        
        # In step callback, after action completes:
        await extractor.capture_after_action(action_type, typed_value, step_number)
        
        # After successful run:
        await extractor.save_to_database()
    """
    
    def __init__(self, university_code: str, job_id: str):
        self.session = EnhancedExtractionSession(
            university_code=university_code,
            job_id=job_id
        )
        self._page = None
        self._seen_selectors = set()
        self._click_tracker_installed = False
    
    def set_page(self, page):
        """Set the Playwright page reference."""
        self._page = page
        self._click_tracker_installed = False
    
    async def ensure_click_tracker(self):
        """Ensure click tracker is installed on current page."""
        if not self._click_tracker_installed and self._page:
            await install_click_tracker(self._page)
            self._click_tracker_installed = True
    
    async def capture_after_action(
        self,
        action_type: str,
        typed_value: str = None,
        step_number: int = 0,
        current_url: str = None
    ) -> Optional[CapturedSelector]:
        """
        Capture selector after an action is performed.
        Call this RIGHT AFTER the LLM performs an action.
        
        Args:
            action_type: 'type', 'click', 'select', 'upload'
            typed_value: The value that was typed (if input action)
            step_number: Current step number
            current_url: Current page URL
        """
        if not self._page:
            return None
        
        # Update URL tracking
        if current_url:
            self.session.current_url = current_url
            self.session.pages_seen.add(current_url)
        
        # Small delay to ensure DOM is updated
        await asyncio.sleep(0.1)
        
        # Capture based on action type
        capture_result = None
        
        if action_type in ('type', 'input'):
            # For input actions, capture the focused element
            capture_result = await capture_focused_element_selector(self._page)
            action_type = 'type'
            
        elif action_type in ('click', 'select'):
            # For clicks, try to get last clicked element
            await self.ensure_click_tracker()
            capture_result = await capture_last_clicked_selector(self._page)
            
            # Fallback to focused element
            if not capture_result:
                capture_result = await capture_focused_element_selector(self._page)
        
        if not capture_result:
            return None
        
        # Build the best selector
        selector_value, selector_type = build_best_selector(capture_result)
        
        if not selector_value:
            return None
        
        # Skip if already seen
        if selector_value in self._seen_selectors:
            return None
        
        # Infer field name
        field_name = infer_field_name_from_capture(capture_result, typed_value)
        
        # Create capture record
        captured = CapturedSelector(
            field_name=field_name,
            selector_value=selector_value,
            selector_type=selector_type,
            action_type=action_type,
            page_url=self.session.current_url,
            typed_value=typed_value,
            step_number=step_number,
            raw_capture=capture_result
        )
        
        self.session.captures.append(captured)
        self._seen_selectors.add(selector_value)
        
        print(f"[Extractor]  Captured: {field_name} → {selector_value}")
        
        return captured
    
    def detect_page_name(self, url: str) -> str:
        """Detect page name from URL."""
        url_lower = url.lower()
        
        patterns = {
            "login": ["/login", "/signin", "/auth"],
            "page_1": ["/page/1", "page=1", "/step/1", "/step1"],
            "page_2": ["/page/2", "page=2", "/step/2", "/step2"],
            "page_3": ["/page/3", "page=3", "/step/3", "/step3"],
            "personal": ["/personal", "/information"],
            "documents": ["/document", "/upload", "/files"],
            "review": ["/review", "/summary", "/confirm"],
        }
        
        for page_name, keywords in patterns.items():
            for keyword in keywords:
                if keyword in url_lower:
                    return page_name
        
        return "main"
    
    async def save_to_database(self) -> int:
        """Save all captured selectors to database."""
        from core.university_status import save_selector
        
        saved_count = 0
        
        for capture in self.session.captures:
            try:
                page_name = self.detect_page_name(capture.page_url)
                
                await save_selector(
                    university_code=self.session.university_code,
                    page_name=page_name,
                    field_name=capture.field_name,
                    selector_value=capture.selector_value,
                    selector_type=capture.selector_type,
                    action_type=capture.action_type,
                )
                saved_count += 1
                
            except Exception as e:
                print(f"[Extractor] Failed to save {capture.field_name}: {e}")
        
        print(f"[Extractor]  Saved {saved_count}/{len(self.session.captures)} selectors")
        return saved_count
    
    def get_summary(self) -> dict:
        """Get extraction summary."""
        return {
            "university": self.session.university_code,
            "job_id": self.session.job_id,
            "total_captured": len(self.session.captures),
            "pages_seen": list(self.session.pages_seen),
            "fields": [c.field_name for c in self.session.captures],
        }