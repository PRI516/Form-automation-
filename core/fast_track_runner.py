"""
Fast-Track Playwright Runner
-----------------------------
Executes form filling using saved selectors.
Zero LLM tokens consumed.

Usage:
    runner = FastTrackRunner("greenwich")
    success = await runner.execute(payload_data)
"""

import asyncio
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
from enum import Enum
from playwright.async_api import async_playwright, Page, Browser, TimeoutError as PlaywrightTimeout


class FastTrackResult(Enum):
    SUCCESS = "success"
    NO_SELECTORS = "no_selectors"
    SELECTOR_FAILED = "selector_failed"
    NAVIGATION_FAILED = "navigation_failed"
    TIMEOUT = "timeout"
    EXCEPTION = "exception"


@dataclass
class FieldMapping:
    """Maps a payload field to its selector."""
    field_name: str
    selector_value: str
    selector_type: str
    action_type: str
    page_name: str
    value: Any = None  # Filled from payload


@dataclass
class FastTrackReport:
    """Report of fast-track execution."""
    result: FastTrackResult
    message: str
    fields_filled: int = 0
    fields_failed: int = 0
    failed_field: str = None
    failed_selector: str = None
    elapsed_seconds: float = 0


class FastTrackRunner:
    """
    Executes form filling using pure Playwright with saved selectors.
    
    Flow:
    1. Load selectors from database
    2. Map payload data to selectors
    3. Execute Playwright commands (type, click, select, upload)
    4. Return success or specific failure point
    """
    
    def __init__(
        self, 
        university_code: str,
        headless: bool = True,
        timeout_per_field: int = 5000,  # 5 seconds per field
        total_timeout: int = 180000,     # 3 minutes total
    ):
        self.university_code = university_code
        self.headless = headless
        self.timeout_per_field = timeout_per_field
        self.total_timeout = total_timeout
        
        self.selectors: List[FieldMapping] = []
    
    async def load_selectors(self) -> bool:
        """Load selectors from database."""
        from core.university_status import get_selectors, has_selectors
        
        if not await has_selectors(self.university_code):
            print(f"[FastTrack] No selectors found for {self.university_code}")
            return False
        
        selector_rows = await get_selectors(self.university_code)
        
        self.selectors = [
            FieldMapping(
                field_name=row["field_name"],
                selector_value=row["selector_value"],
                selector_type=row["selector_type"],
                action_type=row["action_type"],
                page_name=row["page_name"],
            )
            for row in selector_rows
        ]
        
        print(f"[FastTrack] Loaded {len(self.selectors)} selectors for {self.university_code}")
        return len(self.selectors) > 0
    
    def map_payload_to_selectors(self, data: dict) -> int:
        """
        Map payload data to selectors.
        Returns count of fields that have both selector AND value.
        """
        mapped_count = 0
        
        # Flatten the payload for easier matching
        flat_data = self._flatten_payload(data)
        
        for mapping in self.selectors:
            # Try to find matching value in payload
            value = self._find_value_for_field(mapping.field_name, flat_data, data)
            if value is not None:
                mapping.value = value
                mapped_count += 1
        
        print(f"[FastTrack] Mapped {mapped_count}/{len(self.selectors)} fields to payload values")
        return mapped_count
    
    def _flatten_payload(self, data: dict, prefix: str = "") -> Dict[str, Any]:
        """Flatten nested dict to single-level with dot notation keys."""
        flat = {}
        
        for key, value in data.items():
            full_key = f"{prefix}.{key}" if prefix else key
            
            if isinstance(value, dict):
                flat.update(self._flatten_payload(value, full_key))
            else:
                # Add with multiple key variations
                flat[full_key.lower()] = value
                flat[key.lower()] = value
                # Also add snake_case version
                snake_key = self._to_snake_case(key)
                flat[snake_key] = value
        
        return flat
    
    def _to_snake_case(self, name: str) -> str:
        """Convert camelCase or space-separated to snake_case."""
        import re
        # Insert underscore before uppercase letters
        s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
        # Insert underscore before uppercase followed by lowercase
        s2 = re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1)
        # Replace spaces and hyphens with underscore
        s3 = re.sub(r'[\s\-]+', '_', s2)
        return s3.lower()
    
    def _find_value_for_field(self, field_name: str, flat_data: dict, original_data: dict) -> Any:
        """Try to find a value for a field using various matching strategies."""
        field_lower = field_name.lower()
        
        # Direct match
        if field_lower in flat_data:
            return flat_data[field_lower]
        
        # Partial match (field name contains or is contained)
        for key, value in flat_data.items():
            if field_lower in key or key in field_lower:
                return value
        
        # Common field mappings
        field_aliases = {
            "first_name": ["forenames", "given_name", "firstname"],
            "last_name": ["surname", "family_name", "lastname"],
            "email": ["email_id", "email_address"],
            "phone": ["mobile", "telephone", "mobile_phone"],
            "date_of_birth": ["dob", "birth_date", "birthdate"],
            "passport_number": ["passport", "passport_no"],
        }
        
        if field_lower in field_aliases:
            for alias in field_aliases[field_lower]:
                if alias in flat_data:
                    return flat_data[alias]
        
        return None
    
    async def execute_on_cdp_url(
        self,
        data: dict,
        cdp_url: str,
        target_url: str,
    ) -> FastTrackReport:
        """
        Execute fast-track form filling by dynamically attaching Playwright to an existing CDP session.
        """
        import time
        from playwright.async_api import async_playwright
        start_time = time.time()
        
        # Load selectors
        if not self.selectors:
            if not await self.load_selectors():
                return FastTrackReport(
                    result=FastTrackResult.NO_SELECTORS,
                    message=f"No selectors available for {self.university_code}",
                    elapsed_seconds=time.time() - start_time
                )
            
            
        # Check if any fields are mapped BEFORE attaching Playwright
        has_unconsumed = any(m.value is not None for m in self.selectors)
        if not has_unconsumed:
            return FastTrackReport(
                result=FastTrackResult.NO_SELECTORS,
                message="All known fields have already been consumed or none were mapped",
                elapsed_seconds=time.time() - start_time
            )
            
        fields_filled = 0
        failed_field = None
        failed_selector = None
        
        try:
            async with async_playwright() as p:
                pw_browser = await p.chromium.connect_over_cdp(cdp_url)
                
                # Find the correct page context by URL
                page = None
                for context in pw_browser.contexts:
                    for p_page in context.pages:
                        if p_page.url == target_url:
                            page = p_page
                            break
                    if page: break
                            
                if not page:
                    page = pw_browser.contexts[0].pages[0] # Fallback to first tab
            
                # Execute field mappings
                for mapping in self.selectors:
                    if mapping.value is None:
                        continue  # Skip unmapped or previously consumed fields
                    
                    try:
                        success = await self._execute_action(mapping, page)
                        if success:
                            fields_filled += 1
                            mapping.value = None # Mark as consumed so it isn't refilled later
                            print(f"[FastTrack] [OK] {mapping.field_name}")
                            
                    except PlaywrightTimeout:
                        failed_field = mapping.field_name
                        failed_selector = mapping.selector_value
                        print(f"[FastTrack] [FAIL] Timeout: {mapping.field_name} ({mapping.selector_value})")
                        
                        await pw_browser.close()
                        return FastTrackReport(
                            result=FastTrackResult.SELECTOR_FAILED,
                            message=f"Selector timeout: {mapping.field_name}",
                            fields_filled=fields_filled,
                            fields_failed=1,
                            failed_field=failed_field,
                            failed_selector=failed_selector,
                            elapsed_seconds=time.time() - start_time
                        )
                        
                    except Exception as e:
                        failed_field = mapping.field_name
                        failed_selector = mapping.selector_value
                        print(f"[FastTrack] [FAIL] Error: {mapping.field_name} - {str(e)[:100]}")
                        
                        await pw_browser.close()
                        return FastTrackReport(
                            result=FastTrackResult.SELECTOR_FAILED,
                            message=f"Selector failed: {mapping.field_name} - {str(e)[:100]}",
                            fields_filled=fields_filled,
                            fields_failed=1,
                            failed_field=failed_field,
                            failed_selector=failed_selector,
                            elapsed_seconds=time.time() - start_time
                        )
                
                await pw_browser.close()
                
            # Success!
            return FastTrackReport(
                result=FastTrackResult.SUCCESS,
                message=f"Successfully filled {fields_filled} fields on this page",
                fields_filled=fields_filled,
                elapsed_seconds=time.time() - start_time
            )
            
        except Exception as e:
            return FastTrackReport(
                result=FastTrackResult.EXCEPTION,
                message=str(e)[:200],
                fields_filled=fields_filled,
                failed_field=failed_field,
                failed_selector=failed_selector,
                elapsed_seconds=time.time() - start_time
            )
    
    async def _handle_login(self, credentials: tuple, page: Page):
        """Handle login page on a specific page instance."""
        username, password = credentials
        
        username_selectors = ['input[type="email"]', 'input[name="email"]', '#email', '#username']
        password_selectors = ['input[type="password"]', 'input[name="password"]', '#password']
        submit_selectors = ['button[type="submit"]', 'input[type="submit"]', 'button:has-text("Sign in")']
        
        for selector in username_selectors:
            try:
                await page.fill(selector, username, timeout=2000)
                break
            except: continue
                
        for selector in password_selectors:
            try:
                await page.fill(selector, password, timeout=2000)
                break
            except: continue
                
        for selector in submit_selectors:
            try:
                await page.click(selector, timeout=2000)
                await page.wait_for_load_state("networkidle")
                break
            except: continue
    
    async def _execute_action(self, mapping: FieldMapping, page: Page) -> bool:
        """Execute a single field action if the element exists."""
        selector = mapping.selector_value
        value = mapping.value
        action = mapping.action_type
        
        locator = None
        if mapping.selector_type == "id" and not selector.startswith("#"):
            locator = page.locator(f"#{selector}")
        elif mapping.selector_type == "name":
            locator = page.locator(f'[name="{selector}"]')
        elif mapping.selector_type == "aria":
            label = selector.replace("aria/", "")
            locator = page.get_by_label(label).or_(page.get_by_role("textbox", name=label)).or_(page.get_by_role("combobox", name=label)).or_(page.get_by_text(label, exact=True))
        elif mapping.selector_type == "text":
            locator = page.get_by_text(selector.replace("text/", ""))
        else:
            locator = page.locator(selector)
            
        # VERY IMPORTANT: Only attempt to fill if the element exists and is visible on THIS SPECIFIC PAGE
        # If it's 0, FastTrack just ignores it and continues silently without cratering.
        try:
            if await locator.first.count() == 0:
                return False
        except Exception:
            return False
            
        if action == "type":
            el = locator.first
            await el.fill(str(value), timeout=1500)
            # Dispatch native input + change events so React controlled inputs
            # visually update their displayed value (plain fill() updates DOM value
            # but does NOT fire React's synthetic onChange — so the input looks blank)
            try:
                await el.dispatch_event("input")
                await el.dispatch_event("change")
            except Exception:
                pass
            return True
            
        elif action == "click":
            await locator.first.click(timeout=1500)
            return True
            
        elif action == "select":
            try:
                await locator.first.select_option(str(value), timeout=1500)
            except:
                await locator.first.click(timeout=1500)
                await page.keyboard.type(str(value))
                await page.keyboard.press("Enter")
            return True
            
        elif action == "upload":
            await locator.first.set_input_files(str(value), timeout=1500)
            return True
            
        return False


# ══════════════════════════════════════════════════════════════════════════════
# HELPER: Check if fast-track is available for a university
# ══════════════════════════════════════════════════════════════════════════════

async def can_use_fast_track(university_code: str, min_selectors: int = 5) -> bool:
    """Check if a university has enough selectors for fast-track."""
    from core.university_status import get_selectors
    
    selectors = await get_selectors(university_code)
    verified = [s for s in selectors if s.get("is_verified", False)]
    
    return len(verified) >= min_selectors