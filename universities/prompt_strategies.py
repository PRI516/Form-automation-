import json
import os
from pathlib import Path
from enum import Enum
from typing import Optional

PROFILE_PATH = Path(__file__).parent / "profiles.json"



SAFE_DROPDOWN_JS = """
(function(){{
  const options = Array.from(document.querySelectorAll('mat-option'));
  const target = options.find(
    opt => opt.textContent.trim().toLowerCase().includes("{target_text}".toLowerCase())
  );

  if (target) {{
    target.scrollIntoView({{block:"center"}});
    target.click();
    return "SUCCESS";
  }}

  return "NOT_FOUND";
}})();
"""

class DropdownStrategy(Enum):
    STANDARD = "standard"
    NON_FILTERING = "non_filtering"

def get_global_rules(strategies: list[DropdownStrategy] = None) -> str:
    rules = [
        "- Do NOT read files, PDFs, emails, or memory.",
        "- Do NOT guess missing values.",
        "- Do NOT auto-correct values.",
        "- Do NOT invent UI elements.",
        "- Do NOT loop.",
        "- Do NOT skip steps.",
        "- Do NOT proceed if validation fails.",
        "- Do NOT proceed on partial success.",
        "- Only act on visible, verified UI elements."
    ]

    special_rules = ""
    if strategies and DropdownStrategy.NON_FILTERING in strategies:
        special_rules = """
SPECIAL RULE — NON-FILTERING DROPDOWNS

If autocomplete does NOT filter after typing:
- Do NOT retry more than once
- Immediately scan all mat-option elements
- Locate target text
- Click directly

Do NOT rely on scrolling alone.
"""

    return f"""
GLOBAL RULES (MANDATORY)
===========================

CRITICAL — IMMUTABLE CODE RULE

When using JavaScript:
- Use ONLY the exact code provided in instructions
- Do NOT modify spelling
- Do NOT rename variables
- Do NOT rewrite functions
- Do NOT paraphrase code
- NEVER type: froom, doocument, documentt, fromm

Any deviation = FAILURE.

CRITICAL — DATE INPUT RULE

For Date of Birth, IELTS dates, or ANY date field:
- NEVER type dates manually
- ONLY use calendar/date picker
- Typing dates = automatic FAILURE

CRITICAL — DROPDOWN RULE

For ALL dropdowns (Country, State, City, etc.):
- Use JS-FIRST strategy
- Prefer SAFE_DROPDOWN_JS over typing
- Do NOT scan full DOM unnecessarily

CRITICAL — VALIDATION RULE

Before clicking 'Next' in ANY section:
- Verify NO red error text
- Verify NO 'Required' labels visible
- Verify NO warning banners
- If ANY validation error → Fix before continuing

CRITICAL — URL LOCK

Only use the exact URLs provided in instructions.
- Do NOT modify.
- Do NOT retype.
- Do NOT infer.

LOGGING DISCIPLINE
- All reports and summaries must use correct spelling.
- Do NOT invent new labels.

{special_rules}
{chr(10).join(rules)}

If any step fails → STOP and return ERROR.
"""

def get_dropdown_instruction(strategy: DropdownStrategy, field_name: str, value_var: str) -> str:
    """Generates instructions for a dropdown field based on the strategy."""
    
    if strategy == DropdownStrategy.NON_FILTERING:
        return f"""
Field: {field_name}

1. Click input
2. Clear field
3. Type: "{value_var}"
4. Wait 2s
5. If dropdown filters → click "{value_var}"

IF NOT FILTERED:

6. Collect ALL mat-option elements
7. Find element where text == "{value_var}"
8. Click directly
9. Verify value

Do NOT scroll blindly.
Do NOT retry more than once.
""".strip()
    
    else:  # Standard
        return f"""
Field: {field_name}

1. Click input field.
2. Clear completely.
3. Type exactly: "{value_var}"
4. Wait 2 seconds.
5. Wait until dropdown appears.
6. Find mat-option with text:
   "{value_var}"
7. Click that option.
8. Verify field value == "{value_var}"

If dropdown does not appear → retry once.
If still fails → STOP.

Do NOT continue unless step succeeds.
""".strip()

def load_profile(university_code: str) -> dict:
    """Loads the profile for a given university."""
    if not os.path.exists(PROFILE_PATH):
        return {}
    
    try:
        with open(PROFILE_PATH, "r") as f:
            profiles = json.load(f)
        return profiles.get(university_code, {})
    except Exception:
        return {}

def update_profile(university_code: str, updates: dict):
    """Updates the profile for a given university."""
    profiles = {}
    if os.path.exists(PROFILE_PATH):
        try:
            with open(PROFILE_PATH, "r") as f:
                profiles = json.load(f)
        except Exception:
            pass
            
    if university_code not in profiles:
        profiles[university_code] = {}
        
    profiles[university_code].update(updates)
    
    with open(PROFILE_PATH, "w") as f:
        json.dump(profiles, f, indent=4)