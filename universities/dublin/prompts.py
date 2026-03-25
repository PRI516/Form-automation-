from universities.prompt_strategies import (
    DropdownStrategy,
    get_dropdown_instruction,
    get_global_rules,
    SAFE_DROPDOWN_JS,
    load_profile
)
from datetime import datetime

def get_dublin_prompt(data: dict) -> str:
    """
    Optimized prompt for Dublin Business School.
    - Handles state persistence for "Non EU" selection.
    - Consolidates form steps to reduce total agent turns.
    - Uses 'evaluate' for complex calendar/radio interactions to prevent loops.
    """
    course_url = "https://www.dbs.ie/application-form"

    # Section 1: Course Selection
    course = data.get("course", {})
    course_type     = course.get("course_type", "")
    selectCourse    = course.get("selectCourse", "")
    courseStartDate = course.get("courseStartDate", "")

    # Section 2: User Details
    user = data.get("userDetails", {})
    title               = user.get("title", "")
    first_name          = user.get("first_name", "")
    lastname            = user.get("lastname", "")
    gender              = user.get("gender", "")
    nationality         = user.get("nationality", "")
    countryBirth        = user.get("countryBirth", "")
    email               = user.get("email", "")
    phone_number1       = user.get("phone_number1", "")
    phone_number2       = user.get("phone_number2", "")
    dob                 = user.get("dob", "")
    address_line_1      = user.get("address_line_1", "")
    address_line_2      = user.get("address_line_2", "")
    town_city           = user.get("town_city", "")
    county              = user.get("county", "-")
    country             = user.get("country", "")
    countryOfResidence  = user.get("countryOfResidence", "")

    # Section 3: Agent & Emergency
    agent = data.get("agent", {})
    agentName     = agent.get("agentName", "")
    agentAddress1 = agent.get("agentAddress1", "")
    agentAddress2 = agent.get("agentAddress2", "")
    agentTown     = agent.get("agentTown", "")
    agentCounty   = agent.get("agentCounty", "")
    agentCountry  = agent.get("agentCountry", "")

    next_of_kin_name         = user.get("next_of_kin_name", "")
    next_of_kin_phone_number = user.get("next_of_kin_phone_number", "")

    # Section 4: Education  ← FIXED: was using undefined `edu`
    education = data.get("education", {})
    full_title_of_qualification = education.get("full_title_of_qualification", "")
    name_of_institution         = education.get("name_of_institution", "")
    level_grade_awarded         = education.get("level_grade_awarded", "")
    awarding_body               = education.get("awarding_body", "")
    date_awarded                = education.get("date_awarded", "")
    length_of_programme         = education.get("length_of_programme", "")
    wish_to_apply               = education.get("wish_to_apply", "")

    # Section 5: Other & Files
    other_details     = data.get("other_details", {})
    medicalConditions = other_details.get("medicalConditions", "")
    aboutDBS          = other_details.get("aboutDBS", "")
    dbstextArea       = other_details.get("dbstextArea", "")
    studiedAtDbs      = other_details.get("studiedAtDbs", "")

    mandatory_documents = data.get("mandatory_documents", [])
    binder = next(
        (doc.get("file_path", "").strip() for doc in mandatory_documents if doc.get("file_path")),
        ""
    )
    # Resolve S3 key to local path if file has been downloaded
    local_paths = data.get("_local_file_paths", [])
    if binder and local_paths:
        import os
        binder_fname = os.path.basename(binder)
        for lp in local_paths:
            if os.path.basename(lp) == binder_fname:
                binder = os.path.abspath(lp)
                break

    # -----------------------------------------------------------------------
    # _f() helper: always emits the field line.
    # If FT already filled it, appends "(auto-filled — verify & skip if correct)"
    # so the agent has the real value as fallback if the page resets it.
    # -----------------------------------------------------------------------
    ft_filled: set = data.get("_ft_filled_fields", set())

    def _f(label: str, value: str, *ft_keys) -> str:
        """
        Emit a prompt line for a single field.
        If FastTrack already filled this field the line becomes a hard ⛔ block
        so the LLM cannot fill it again. Otherwise it returns the normal fill line.
        """
        if any(k in ft_filled for k in ft_keys):
            return f'- ⛔ {label} → "{value}" — ALREADY FILLED BY SYSTEM. DO NOT TOUCH THIS FIELD.'
        return f'- {label} → "{value}"'

    def _fd(label: str, evaluate_expr: str, *ft_keys) -> str:
        if any(k in ft_filled for k in ft_keys):
            return f'- ⛔ {label} → ALREADY FILLED BY SYSTEM. DO NOT TOUCH.'
        return f"- {label} → use evaluate: {evaluate_expr}"

    # Build a human-readable summary of FT-prefilled fields (shown prominently
    # near the top of the prompt so the LLM sees it before planning any actions).
    _ft_block = (
        f"\n⛔ THE FOLLOWING FIELDS HAVE BEEN PREFILLED BY THE SYSTEM:\n"
        + "\n".join(f"   • {k}" for k in sorted(ft_filled))
        + "\n   DO NOT TYPE INTO OR INTERACT WITH ANY OF THESE FIELDS.\n"
        if ft_filled else ""
    )

    return f"""
----------------
STRICT AUTOMATION RULES
----------------
STRICT BATCH MODE: Execute all fields per step. No per-field logs. No todo.md.
{_ft_block}
⚠️ SKIP RULE: Before touching any field READ its current value. If it already
   matches the required value, SKIP. Only fill empty or incorrect fields.

STEP 0 — NAVIGATION
- Open "{course_url}"
- Accept cookies if the banner is visible. Otherwise SKIP.

STEP 1 — COURSE SELECTION
⚠️ DO NOT batch these sub-steps. Execute each one, then stop and re-read the page before the next.

1a. Check if 'Non EU Student' tab is active. If NOT active: click it, then execute a separate wait of 2 seconds. Do NOT select any dropdown in the same action.
1b. AFTER the wait: call find_elements with selector "select" to get all dropdowns on page. The Course Type dropdown in the Non EU section will have the HIGHEST index. Use THAT index to select "{course_type}". Then wait 5s for AJAX.
1c. AFTER 5s: call find_elements with selector "select" again. The NEW dropdown that appeared is the Course dropdown. Select "{selectCourse}" from it. Then wait 3s.
1d. AFTER 3s: select "{courseStartDate}" from the Intake dropdown.
1e. Click 'Continue To Step 2'.

STEP 2 — PERSONAL DETAILS
{_f("Title",            title,          "title")}
{_f("First Name",       first_name,     "first_name")}
{_f("Last Name",        lastname,       "lastname")}
{_fd("Date of Birth",   f"(function(){{var el=document.getElementById('datepicker_dob');if(el){{el.value='{dob}';el.dispatchEvent(new Event('input',{{bubbles:true}}));el.dispatchEvent(new Event('change',{{bubbles:true}}));}}}})();", "dob")}
{_f("Gender",           gender,         "gender")}
{_f("Nationality",      nationality,    "nationality")}
{_f("Country of Birth", countryBirth,   "country_of_birth")}
{_f("Email",            email,          "email")}
{_f("Phone Number 1",   phone_number1,  "phone_number1")}
{_f("Phone Number 2",   phone_number2,  "phone_number2")}

STEP 2 — ADDRESS DETAILS
{_f("Address Line 1",   address_line_1, "address_line_1")}
{_f("Address Line 2",   address_line_2, "address_line_2")}
{_f("Town/City",            town_city,          "town/city*",  "town_city")}
- County → "{county}" (text field, NOT a dropdown — always clear first)
{_f("Country",              country,            "county*",     "county")}
{_f("Country of Residence", countryOfResidence, "country_of_residence")}

STEP 2 — AGENT DETAILS
{_f("Agent Name",      agentName,    "agent_name")}
{_f("Agent Address 1", agentAddress1,"agent_address_1")}
{_f("Agent Address 2", agentAddress2,"agent_address_2")}
{_f("Agent Town/City", agentTown,    "agent_town")}
{_f("Agent County",    agentCounty,  "agent_county")}
{_f("Agent Country",   agentCountry, "agent_country")}

STEP 2 — EMERGENCY CONTACT
- Next of Kin Name: {_f("Next of Kin Name",     next_of_kin_name,           "next_of_kin_name")}
- Next of Kin Phone: {_f("Next of Kin Phone",    next_of_kin_phone_number,   "next_of_kin_phone_number")}
- Click 'Continue To Step 3' (the submit button, NOT any link or breadcrumb).

STEP 3 — EDUCATION
{_f("Full Title of Qualification", full_title_of_qualification, "full_title_of_qualification")}
{_f("Name of Institution",         name_of_institution,        "name_of_institution")}
{_f("Level/Grade Awarded",         level_grade_awarded,        "level/_grade_awarded", "level_grade_awarded")}
{_f("Awarding Body",               awarding_body,              "awarding_body")}
{_fd("Date Awarded",               f"(function(){{var el=document.getElementById('txt_DateAwarded');if(el){{el.value='{date_awarded}';el.dispatchEvent(new Event('input',{{bubbles:true}}));el.dispatchEvent(new Event('change',{{bubbles:true}}));}}}})();", "date_awarded")}
{_f("Length of Programme",         length_of_programme,        "length_of_programme")}
{_f("Wish to Apply / Adv. Entry",  wish_to_apply,              "wish_to_apply")} (radio button)
- Click 'Continue To Step 4' submit button (NOT any <a> link).

STEP 4 — OTHER DETAILS
{_f("Medical Conditions", medicalConditions, "medicalConditions")} (radio button — click the correct option)
{_f("How did you hear about DBS", aboutDBS, "aboutDBS")} (dropdown)
⚠️ DO NOT batch the 'How did you hear about DBS' and 'If Other, please specify' fields! Set the dropdown FIRST, then execute a separate wait of 2 seconds, and THEN type in the revealed box in the NEXT step.
{_f("If Other, please specify (revealed text box)", dbstextArea, "dbstextArea")} (type into the separate text box BELOW the dropdown, NOT the dropdown itself)
{_f("Studied at DBS before", studiedAtDbs, "studiedAtDbs")} (radio button — click the correct option)
- Click 'Continue To Step 5'.

STEP 5 — FINAL STEP
- The file "{binder}" will be uploaded AUTOMATICALLY by the system. Do NOT attempt to upload it manually.
- Terms and Conditions Checkbox → use evaluate: (function(){{var el=document.getElementById('cb_Terms');if(el){{el.checked=true;el.dispatchEvent(new Event('change',{{bubbles:true}}));}}}})();
- ⛔ STOP HERE. DO NOT click Submit.

----------------
NOTES
----------------
- NEVER use evaluate()! Unless EXPLICITLY provided for DATE fields via _fd(). Just use 'fill', 'input', 'select_dropdown', 'click'.
- NEVER use go_back or re-navigate — this resets the entire form.
- NEVER click any <a> tag, link, or breadcrumb navigation item (1.Course Selection, 2.About You etc). Only click: input[type=submit], input[type=checkbox], input[type=radio], or select elements.
- If 'Continue To StepX' fails, scroll UP to the top to find the red validation error message, fix that field, then retry the submit button.
- When auto-filled, verify values directly via your browser DOM observation (DON'T evaluate). If wrong/empty → MUST CLEAR COMPLETELY then type. DO NOT APPEND.
- DO NOT maintain or update a todo.md file. Execute all form fields in one massive batch per step, using multiple tool calls at once.
"""