"""
Selector Extractor
------------------
Intercepts browser-use agent actions and extracts CSS selectors
for later use in fast-track (deterministic) mode.
"""

import re
import json
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class ExtractedAction:
    """Represents a single extracted action with its selector."""
    page_name: str
    field_name: str
    selector_type: str  # css, xpath, id, name
    selector_value: str
    action_type: str    # type, click, select, upload
    value_template: str = None  # e.g., "{first_name}" for mapping
    step_number: int = 0
    url_pattern: str = None
    

@dataclass 
class ExtractionSession:
    """Tracks extractions during a single run."""
    university_code: str
    job_id: str
    actions: List[ExtractedAction] = field(default_factory=list)
    current_page: str = "unknown"
    current_url: str = ""
    started_at: datetime = field(default_factory=datetime.utcnow)
    

class SelectorExtractor:
    """
    Extracts and normalizes selectors from browser-use agent actions.
    
    Usage:
        extractor = SelectorExtractor("greenwich", job_id)
        
        # In step callback:
        extractor.process_step(model_output, browser_state, step_number)
        
        # After successful run:
        selectors = extractor.get_extracted_selectors()
        await extractor.save_to_database()
    """
    
    # Page detection patterns (customize per university)
    PAGE_PATTERNS = {
        "login": ["/login", "/signin", "/auth"],
        "personal_info": ["/personal", "/information", "/details"],
        "address": ["/address", "/contact"],
        "qualifications": ["/qualifications", "/education", "/academic"],
        "documents": ["/documents", "/upload", "/files"],
        "review": ["/review", "/summary", "/confirm"],
    }
    
    # Field name normalization mapping
    FIELD_NORMALIZATIONS = {
        # Common variations -> standard name
        "firstname": "first_name",
        "first_name": "first_name",
        "forename": "first_name",
        "forenames": "first_name",
        "givenname": "first_name",
        
        "lastname": "last_name",
        "last_name": "last_name",
        "surname": "last_name",
        "familyname": "last_name",
        
        "email": "email",
        "emailaddress": "email",
        "email_address": "email",
        
        "phone": "phone",
        "mobile": "phone",
        "telephone": "phone",
        "phonenumber": "phone",
        
        "dob": "date_of_birth",
        "dateofbirth": "date_of_birth",
        "birthdate": "date_of_birth",
        
        "passport": "passport_number",
        "passportnumber": "passport_number",
        "passportno": "passport_number",
    }
    
    def __init__(self, university_code: str, job_id: str):
        self.session = ExtractionSession(
            university_code=university_code,
            job_id=job_id
        )
        self._seen_selectors = set()  # Avoid duplicates
    
    def process_step(
        self, 
        model_output: Any, 
        browser_state: Any, 
        step_number: int,
        current_url: str = None
    ):
        """
        Process a single agent step and extract selector information.
        Called from the step callback.
        """
        if current_url:
            self.session.current_url = current_url
            self.session.current_page = self._detect_page(current_url)
        
        # Extract actions from model output
        actions = getattr(model_output, "action", []) or []
        
        for action in actions:
            extracted = self._extract_from_action(action, step_number)
            if extracted and extracted.selector_value not in self._seen_selectors:
                self.session.actions.append(extracted)
                self._seen_selectors.add(extracted.selector_value)
                print(f"[Extractor]  Captured: {extracted.field_name} -> {extracted.selector_value}")
    
    def _detect_page(self, url: str) -> str:
        """Detect current page name from URL."""
        url_lower = url.lower()
        for page_name, patterns in self.PAGE_PATTERNS.items():
            for pattern in patterns:
                if pattern in url_lower:
                    return page_name
        return "unknown"
    
    def _extract_from_action(self, action: Any, step_number: int) -> Optional[ExtractedAction]:
        """Extract selector info from a single action."""
        
        # Handle different action formats from browser-use
        action_dict = self._action_to_dict(action)
        if not action_dict:
            return None
        
        # Determine action type and extract selector
        action_type = None
        selector_value = None
        field_name = None
        
        # Check for input_text action
        if "input_text" in action_dict:
            input_data = action_dict["input_text"]
            action_type = "type"
            selector_value = self._extract_selector_from_input(input_data)
            field_name = self._infer_field_name(input_data, selector_value)
        
        # Check for click action
        elif "click_element" in action_dict:
            click_data = action_dict["click_element"]
            action_type = "click"
            selector_value = self._extract_selector_from_input(click_data)
            field_name = self._infer_field_name(click_data, selector_value)
        
        # Check for select_option action
        elif "select_option" in action_dict:
            select_data = action_dict["select_option"]
            action_type = "select"
            selector_value = self._extract_selector_from_input(select_data)
            field_name = self._infer_field_name(select_data, selector_value)
        
        # Check for upload action
        elif "upload_file" in action_dict:
            upload_data = action_dict["upload_file"]
            action_type = "upload"
            selector_value = self._extract_selector_from_input(upload_data)
            field_name = self._infer_field_name(upload_data, selector_value) or "file_upload"
        
        if not selector_value or not action_type:
            return None
        
        # Normalize field name
        field_name = self._normalize_field_name(field_name or "unknown")
        
        # Determine selector type
        selector_type = self._determine_selector_type(selector_value)
        
        return ExtractedAction(
            page_name=self.session.current_page,
            field_name=field_name,
            selector_type=selector_type,
            selector_value=selector_value,
            action_type=action_type,
            step_number=step_number,
            url_pattern=self.session.current_url,
        )
    
    def _action_to_dict(self, action: Any) -> Optional[Dict]:
        """Convert action object to dictionary."""
        if isinstance(action, dict):
            return action
        
        # Try to extract from Pydantic model
        if hasattr(action, "model_dump"):
            return action.model_dump()
        if hasattr(action, "dict"):
            return action.dict()
        if hasattr(action, "__dict__"):
            return action.__dict__
        
        return None
    
    def _extract_selector_from_input(self, data: Any) -> Optional[str]:
        """Extract selector string from action data."""
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            # Common keys where selector might be stored
            for key in ["selector", "element", "index", "xpath", "css", "id"]:
                if key in data:
                    val = data[key]
                    if isinstance(val, int):
                        # Index-based selection - convert to nth-child or similar
                        return f"[data-index='{val}']"
                    return str(val)
        return None
    
    def _infer_field_name(self, data: Any, selector: str) -> Optional[str]:
        """Try to infer a meaningful field name."""
        # Try from action data
        if isinstance(data, dict):
            for key in ["field", "name", "label", "aria-label"]:
                if key in data and data[key]:
                    return str(data[key])
        
        # Try to extract from selector
        if selector:
            # Match id="something" or #something
            id_match = re.search(r'#([\w-]+)|id=["\']?([\w-]+)', selector)
            if id_match:
                return id_match.group(1) or id_match.group(2)
            
            # Match name="something"
            name_match = re.search(r'name=["\']?([\w-]+)', selector)
            if name_match:
                return name_match.group(1)
            
            # Match placeholder
            placeholder_match = re.search(r'placeholder=["\']?([^"\'>\]]+)', selector)
            if placeholder_match:
                return placeholder_match.group(1).replace(" ", "_").lower()
        
        return None
    
    def _normalize_field_name(self, name: str) -> str:
        """Normalize field name to standard format."""
        # Clean up the name
        name = name.lower().strip()
        name = re.sub(r'[^a-z0-9_]', '', name.replace("-", "_").replace(" ", "_"))
        
        # Apply normalizations
        return self.FIELD_NORMALIZATIONS.get(name, name)
    
    def _determine_selector_type(self, selector: str) -> str:
        """Determine the type of selector."""
        if selector.startswith("//") or selector.startswith("(//"):
            return "xpath"
        if selector.startswith("#"):
            return "id"
        if "id=" in selector or "id =" in selector:
            return "id"
        if "name=" in selector:
            return "name"
        return "css"
    
    def get_extracted_selectors(self) -> List[Dict]:
        """Get all extracted selectors as dictionaries."""
        return [
            {
                "page_name": a.page_name,
                "field_name": a.field_name,
                "selector_type": a.selector_type,
                "selector_value": a.selector_value,
                "action_type": a.action_type,
                "step_number": a.step_number,
            }
            for a in self.session.actions
        ]
    
    async def save_to_database(self) -> int:
        """Save all extracted selectors to database. Returns count saved."""
        from core.university_status import save_selector
        
        saved_count = 0
        for action in self.session.actions:
            try:
                await save_selector(
                    university_code=self.session.university_code,
                    page_name=action.page_name,
                    field_name=action.field_name,
                    selector_value=action.selector_value,
                    selector_type=action.selector_type,
                    action_type=action.action_type,
                )
                saved_count += 1
            except Exception as e:
                print(f"[Extractor] Failed to save {action.field_name}: {e}")
        
        print(f"[Extractor]  Saved {saved_count}/{len(self.session.actions)} selectors to database")
        return saved_count
    
    def get_summary(self) -> Dict:
        """Get extraction session summary."""
        return {
            "university": self.session.university_code,
            "job_id": self.session.job_id,
            "total_extracted": len(self.session.actions),
            "pages_seen": list(set(a.page_name for a in self.session.actions)),
            "fields": [a.field_name for a in self.session.actions],
        }
