"""
Cached selectors for University of Greenwich automation.
These are stable selectors discovered from successful runs.
Using these first speeds up execution significantly.
"""

GREENWICH_SELECTORS = {
    # Section 3: Degree Program
    "start_date": "mat-select-12",
    "level": "mat-select-13",
    "proposed_program": "mat-select-14",
    
    # Section 4: Personal Information
    "title": "mat-select-8",
    "gender": "mat-select-15",
    "country_of_birth": "mat-select-16",
    "residential_category": "mat-select-17",
    "ethnicity": "mat-select-18",
    "disability": "mat-select-19",
    "medical_code": "mat-select-20",
    
    # Section 5: Address
    "country": "mat-select-21",
    "state": "mat-select-22",
    "city": "mat-select-23",
    
    # Section 1: Citizenship
    "domicile": "mat-input-63",
    "citizenship": "mat-input-64",
}

def get_selector_hint(field_key: str) -> str:
    """
    Returns a hint for the agent to try a known selector first.
    Falls back to search if the cached selector doesn't work.
    """
    selector = GREENWICH_SELECTORS.get(field_key, "")
    
    if not selector:
        return ""
    
    return f"""
TRY KNOWN SELECTOR FIRST:
- ID: {selector}
- If not found → Use standard search
"""
