"""
Developer Script: Chrome Recorder JSON to ApplyStack Selectors
--------------------------------------------------------------
Run this script to parse a Chrome DevTools Recorder JSON file
and insert the verified selectors into the database.
"""

import json
import asyncio
from typing import List, Dict
import sys
import os

# Add parent directory to path to allow importing core modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.university_status import save_selector

# ── 1. MAPPING DICTIONARY ──────────────────────────────────────────────────
# Maps the aria-labels (or other Stable selectors) from the JSON
# to our standard Application Payload keys.
WTSD_MAPPING = {
    # Personal Info
    "aria/FIRST NAME": "first_name",
    "aria/LAST NAME": "last_name",
    "aria/STUDENT EMAIL": "email",
    "aria/Students phone number": "phone",
    
    # Dropdowns (Searchable)
    "aria/Search": "__search_input__",  # Special case for popover search
    "aria/Indian": "nationality",
    "aria/Male": "gender",
    "aria/India - West Bengal": "address_state",
    
    # Dropdowns (Standard)
    "aria/Sept-Oct 2026": "intake",
    "aria/UK - University": "campus",
    "text/Birmingham": "campus", # Sometimes recorder falls back to text
    "aria/Postgraduate Taught": "level_of_study",
    "aria/Self Funding": "funding_source",
    "aria/Parents/Legal Guardian": "emergency_contact_relationship",
    
    # Yes/No Questions (Usually mapped by the question context in real apps, 
    # but here we map the specific 'No/Yes' clicks to the fields they answer)
    # The NoteForms structure makes these tricky, so we rely on the sequence 
    # or specific text if available.
    
    # Course Selection (Specific ID or Text)
    "aria/COURSE NAME": "course_name",
    
    # Agency Info
    "aria/AGENCY NAME": "agency_name",
    "aria/EMAIL": "agency_email",
    "aria/CONTACT NUMBER": "agency_phone",
    
    # Additional Info
    "aria/PASSPORT NUMBER": "passport_number",
    "aria/PREVIOUS INSTITUTION NAME": "previous_institution",
    "aria/QUALIFICATION": "highest_qualification",
    "aria/QUALIFICATION COMPLETED YEAR": "qualification_year",
    
    # Document Uploads (Identified by order or specific block IDs, 
    # but for fast-track we just need any valid file input)
    "xpath///*[@id=\"block-m%5CVN\"]/div/div[1]/div/div/div[1]/div/input": "passport_doc",
    "xpath///*[@id=\"block-cHk%7C\"]/div/div[1]/div/div/div[1]/div/input": "academics_doc",
    "xpath///*[@id=\"block-tGG%7B\"]/div/div[1]/div/div/div[1]/div/input": "english_test_doc",
    "xpath///*[@id=\"block-Mcgg\"]/div/div[1]/div/div/div[1]/div/input": "cv_doc",
    "xpath///*[@id=\"block-P%7BB%5B\"]/div/div[1]/div/div[1]/div[1]/div/input": "sop_doc",
    "xpath///*[@id=\"block-XgsZ\"]/div/div[1]/div/div/div[1]/div/input": "portfolio_doc",
    "xpath///*[@id=\"block-Lk%40D\"]/div/div[1]/div/div/div[1]/div/input": "other_doc",
}


def get_best_selector(selectors_array: List[List[str]]) -> str:
    """Finds the most stable selector from the Recorder's options."""
    # Flatten the array
    flat_selectors = [item for sublist in selectors_array for item in sublist]
    
    # 1. Prefer ARIA labels (most stable)
    for sel in flat_selectors:
        if sel.startswith("aria/"):
            return sel
            
    # 2. Prefer specific text
    for sel in flat_selectors:
        if sel.startswith("text/"):
            return sel
            
    # 3. Prefer names or types
    for sel in flat_selectors:
        if "name=" in sel or "type=" in sel:
            return sel
            
    # 4. Fallback to strict XPath (for inputs without good attributes)
    for sel in flat_selectors:
        if sel.startswith("xpath/"):
            return sel.replace("xpath/", "")
            
    # 5. Fallback to whatever is first (usually CSS path, but might have dynamic IDs)
    return flat_selectors[0] if flat_selectors else ""

def map_to_field_name(best_selector: str) -> str:
    """Maps the best selector to our database field name."""
    # Direct match in mapping
    if best_selector in WTSD_MAPPING:
        return WTSD_MAPPING[best_selector]
        
    # Partial match for text/aria (e.g. text/Next -> ignore or map to special action)
    if best_selector.startswith("text/"):
        text_val = best_selector.replace("text/", "")
        for key, val in WTSD_MAPPING.items():
            if text_val in key:
                return val
                
    return None

async def parse_and_insert(json_filepath: str, university_code: str):
    print(f"Loading recording from {json_filepath}...")
    
    with open(json_filepath, 'r') as f:
        data = json.load(f)
        
    steps = data.get("steps", [])
    print(f"Found {len(steps)} steps.")
    
    saved_count = 0
    current_page = "application_form"
    
    for step in steps:
        step_type = step.get("type")
        
        # We only care about inputs (change) and clicks for standard fast-track
        if step_type not in ["change", "click"]:
            continue
            
        action_type = "type" if step_type == "change" else "click"
        
        # Determine if it's an upload (NoteForms uses input[type=file] often hidden inside divs)
        if step_type == "change" and str(step.get("value", "")).startswith("C:\\fakepath\\"):
            action_type = "upload"
            
        selectors = step.get("selectors", [])
        if not selectors:
            continue
            
        best_selector = get_best_selector(selectors)
        if not best_selector:
            continue
            
        # Map to our standard field names
        field_name = map_to_field_name(best_selector)
        
        if field_name:
            if field_name == "__search_input__":
                # We skip the generic search input and handle the dropdown logic in the runner
                continue
                
            # Convert Recorder selector syntax to Playwright syntax
            pl_selector = best_selector
            sel_type = "css"
            
            if pl_selector.startswith("aria/"):
                # Playwright has a special get_by_label or get_by_role, 
                # but for pure CSS selector evaluation, we can use an internal marker.
                # Here we just store it; the FastTrackRunner will interpret it.
                sel_type = "aria"
            elif pl_selector.startswith("text/"):
                sel_type = "text"
            elif pl_selector.startswith("//"):
                sel_type = "xpath"
                
            print(f"Mapping: {best_selector} -> {field_name} ({action_type})")
            
            # Save to Database
            await save_selector(
                university_code=university_code,
                page_name=current_page,
                field_name=field_name,
                selector_value=pl_selector,
                selector_type=sel_type,
                action_type=action_type
            )
            saved_count += 1
            
    print(f"\nSuccess! Parsed and saved {saved_count} selectors to the database for {university_code}.")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python parse_recording.py <path_to_json_file>")
        sys.exit(1)
        
    filepath = sys.argv[1]
    asyncio.run(parse_and_insert(filepath, "wtsd"))
