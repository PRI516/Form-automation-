from universities.prompt_strategies import (
    DropdownStrategy,
    get_dropdown_instruction,
    get_global_rules,
    SAFE_DROPDOWN_JS,
    load_profile
)
from datetime import datetime


def get_greenwich_prompt(data: dict, username: str, password: str) -> str:
    """
    Optimized, deterministic prompt for University of Greenwich automation.
    Based on successful execution paths.
    """

    # -----------------------------
    # SECTION 1: BASIC INFO
    # -----------------------------

    residing_uk = data.get("residing_in_uk", "")
    domicile = data.get("domicile_country", "")
    citizenship = data.get("citizenship_country", "")

    # -----------------------------
    # SECTION 2: COUNSELLOR
    # -----------------------------

    counsellor = data.get("section_2_application", {})
    counsellor_name = counsellor.get("Counsellor name", "Jaspreet Kaur")
    counsellor_email = counsellor.get("Counsellor email", "gre@ucol.co.uk")

    # -----------------------------
    # SECTION 3: DEGREE PROGRAM
    # -----------------------------

    degree = data.get("section_3_degree_program", {})

    start_date = degree.get("Start date", "")
    level = degree.get("Level", "")
    proposed_program = degree.get("Proposed program", "")

    # -----------------------------
    # SECTION 4: PERSONAL INFO
    # -----------------------------

    personal = data.get("section_4_personal_information", {})

    title = personal.get("Title", "")
    forenames = personal.get("Forenames (As in passport)", "")
    surname = personal.get("Surname (As in Passport)", "")
    email_id = personal.get("Email id", "")

    dob_raw = personal.get("Date of birth", "")
    dob = ""

    if dob_raw:
        for fmt in ("%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                dob = datetime.strptime(dob_raw, fmt).strftime("%d/%m/%Y")
                break
            except ValueError:
                continue

    passport = personal.get("Passport number", "")

    gender = personal.get("Gender", "")
    birth_country = personal.get("Country of birth", "")
    residential = personal.get("Residential category", "")
    ethnicity = personal.get("Ethnicity", "")
    disability = personal.get("Disability", "")
    medical = personal.get("Medical code", "")

    studied_uk = personal.get("Have you studied in UK before?", "")
    visa_required = personal.get("Do you require a Student Visa to study in the UK?", "")
    visa_refusal = personal.get("Has the student received a visa refusal before?", "")

    # -----------------------------
    # SECTION 5: ADDRESS
    # -----------------------------

    address = data.get("section_5_address", {})

    country = address.get("Country", "")
    state = address.get("State/Province", "")
    city = address.get("City", "")
    city_other = address.get("City (other)", "")

    zip_code = address.get("Zip Code/Postal Code", "")
    addr1 = address.get("Address line 1", "")
    addr2 = address.get("Address line 2", "")
    addr3 = address.get("Address line 3", "")

    mobile = address.get("Mobile phone", "")
    home = address.get("Home phone", "")

    # -----------------------------
    # SECTION 6: IELTS
    # -----------------------------

    english = data.get("section_6_english_qualifications", {})
    

    # ---------------------------
    # Qualification
    # ---------------------------
     
    qual_fields = data.get("qualifications", [])


    # -----------------------------
    # DOCUMENTS
    # -----------------------------

    mandatory_docs = data.get("mandatory_documents", [])

    other_docs = data.get("other_documents", [])

    #-------------------------------
    # Other Details
    #-------------------------------

    other_details = data.get("otherDetails", {})
    appId = other_details.get("application_id", "")

    # -----------------------------
    # PROFILE + RULES
    # -----------------------------

    profile = load_profile("greenwich")

    dropdown_strategy = profile.get("dropdown_strategy", "standard")

    try:
        strategy = DropdownStrategy(dropdown_strategy)
    except ValueError:
        strategy = DropdownStrategy.STANDARD

    global_rules = get_global_rules([strategy])

    safe_js = SAFE_DROPDOWN_JS.format(target_text="TARGET_TEXT_HERE")

    # -----------------------------
    # FINAL PROMPT
    # -----------------------------

    return f"""
You are a STRICT browser automation agent for University of Greenwich.

You MUST follow instructions EXACTLY.

===========================
GLOBAL RULES
===========================

- Do NOT read PDFs or files
- Do NOT guess values
- Do NOT retry more than twice
- Use JavaScript for Angular dropdowns
- Always use date picker for DOB
- Never fabricate success
- **CRITICAL STEP SEPARATION**: You MUST separate 'input' and 'click' actions.
    1. Fill all fields/inputs on the current section in one step.
    2. Then, in a COMPLETELY SEPARATE step, click 'Next', 'Save', or 'Submit'.
    3. NEVER combine input and click in the same action sequence.

{global_rules}

===========================
STEP 1 SEARCH APPLICATION
===========================
If {appId} is not present then go to step 2 else It working as it is 
Wait For Open Application Button
Click "Application" Button
Then Click View Application Button
Search only {appId} if not present then go to step 2
Wait For the Application Then Click  Application
Wait For the open page
Do NOT attempt to open New Application.
If Application Not found then Go to step 2

===========================
AFTER APPLICATION OPENS — POPUP & DOCUMENT HANDLER
===========================

You are now on the application page:
https://greenwich.vasuniverse.com/applications/[ID]

If Present "Your application is NOT submitted. Please upload your documents to submit"

Do NOT click the "Documents" button in the top right header.

In the Degree section locate the button:
   "Upload document"

Click ONLY the button labeled:
   Upload document

After clicking "Upload document", wait for the page to load.

Example:
https://greenwich.vasuniverse.com/applications/123456/documents

STEP C — PROCEED TO DOCUMENTS PAGE:

Once on the documents page → Go to PAGE 3 — DOCUMENTS section below.
===========================
STEP 2 — LOG
===========================

Open:
https://greenwich.vasuniverse.com/auth/signin

Email: {username}
Password: {password}

Click Sign In.
If no redirect in 3s → Press Enter.

Confirm profile icon is visible.

===========================
STEP 3 — OPEN FORM
===========================

Open:
https://greenwich.vasuniverse.com/applications/new

Wait for:
"Citizenship and Residency"

===========================
STEP 4 — RESIDENCY
===========================

Select:
"{residing_uk}"

Verify checked.

===========================
STEP 5 — DOMICILE (JS-FIRST)
===========================

Click field.
Type: "{domicile}"
Wait 1s.

Run SAFE JS with target "{domicile}"

Verify value.

===========================
STEP 6 — CITIZENSHIP (JS-FIRST)
===========================

Click field.
Type: "{citizenship}"
Wait 1s.

Run SAFE JS with target "{citizenship}"

Verify value.

===========================
STEP 7 — VALIDATE
===========================

VALIDATION GATE (MANDATORY):

Before clicking Next, verify ALL:

✔ Radio selected
✔ Domicile = "{domicile}"
✔ Citizenship = "{citizenship}"
✔ NO red error text visible
✔ NO "Required" labels visible
✔ NO warning banners

If ANY check fails → Fix before continuing.

Then click Next.

===========================
STEP 8 — COUNSELLOR
===========================

Name: "{counsellor_name}"
Email: "{counsellor_email}"

Click Next.
===========================
STEP 9 — DEGREE PROGRAM
===========================

Use JS-FIRST for all dropdowns.

Start Date: "{start_date}"
Level: "{level}"
Program: "{proposed_program}"
From the available program options on the dropdown, select the option that exactly matches the provided program name.
Rules:
1. The selected option must match the provided program name exactly.
2. Do not select similar or partially matching programs.
3. Ignore differences only in capitalization.
4. If no exact match is found, return "Course Name NOT_FOUND".

VALIDATION GATE:
✔ All dropdowns filled correctly
✔ NO error messages visible

Click Next.

===========================
STEP 10 — PERSONAL INFO
===========================

Title: "{title}"
Forenames: "{forenames}"
Surname: "{surname}"
Email: "{email_id}"
Passport: "{passport}"

Country of Birth: "{birth_country}"
Gender: "{gender}"
Residential: "{residential}"
Ethnicity: "{ethnicity}"
Disability: "{disability}"
Medical: "{medical}"

Studied UK: "{studied_uk}"
Visa Required: "{visa_required}"
Visa Refusal: "{visa_refusal}"

---------------------------
DOB (DATE PICKER ONLY)
---------------------------

Open calendar.
Select year/month/day from "{dob}"

Verify filled.

Click Next.

===========================
STEP 11 — ADDRESS
===========================

Country: "{country}"
State: "{state}"
City: "{city}"
Other: "{city_other}"

Zip: "{zip_code}"
Addr1: "{addr1}"
Addr2: "{addr2}"
Addr3: "{addr3}"

Mobile: "{mobile}"
Home: "{home}"

Click Next.

===========================
STEP 12 — ENGLISH QUALIFICATIONS (COMMIT POINT)
===========================

This is the FINAL section of Page 1.

This step CREATES the Application ID.

Qualification Panels:
1. GCSE English
2. IELTS Academic
3. Oxford ELLT
4. PTE
5. TOEFL
6. Others

RULES:
- Expand ONLY panels with data
- Leave others collapsed
- Do NOT expand empty panels

English Qualification Data:

GCSE English:
{english.get("GCSE English", {})}

IELTS Academic:
{english.get("IELTS Academic", {})}

Oxford ELLT:
{english.get("Oxford ELLT", {})}

PTE:
{english.get("PTE", {})}

TOEFL iBT:
{english.get("TOEFL iBT", {})}

Others:
{english.get("Others", {})}


---------------------------
SAVE & COMMIT
---------------------------

1. Scroll to bottom
2. Click "Save" (NOT Next)
3. Wait up to 10 seconds
4. Verify redirect happens
5. Confirm URL contains:

   /applications/ and /qualifications

Example:
https://greenwich.vasuniverse.com/applications/123456/qualifications

IF redirect does NOT happen:
→ Click Save once more
→ Wait again
→ If still fails → STOP

===========================
PAGE 2 — QUALIFICATIONS
===========================

You are now on a NEW PAGE.

URL format:
/applications/[ID]/qualifications

Fill ALL qualifications below:

{qual_fields}

RULES:
- Use date picker only
- Do not leave required fields empty
- Verify panel saved before adding next

ADDING MULTIPLE:

1. Fill first panel
2. Click "Add qualification"
3. Wait for new panel
4. Fill next
5. Repeat

After ALL done:

1. Scroll down
2. Click "Save"
3. Wait for redirect
4. Confirm URL contains "/documents"

===========================
PAGE 3 — DOCUMENTS
===========================

URL format:
/applications/[ID]/documents

IMPORTANT: When you reach this page, do NOT select files manually. 
Our backend Playwright system will detect the page and automatically inject the files for you.
Wait for it to upload.

To check if uploads are done:
Wait at least 5 to 10 seconds. Check if the file inputs appear filled or if any success message shows.

If all document is not uploaded which provide in json then do not click save. Then Do not execute next step.
If all document is uploaded which provide in json then click save and go to further steps.
Once you are confident the files are uploaded (or if the required wait time has passed):
1. Scroll down
2. Click "Save" or "Submit"
3. Wait for the redirect.

===========================
SAFE JAVASCRIPT
===========================

Replace TARGET_TEXT_HERE and run:

{safe_js}

===========================
SUCCESS
===========================

Stop ONLY when:

✔ You have successfully submitted the application and reached the final confirmation or redirect page.

Reached when page show [ID] - [Full Name OF Student]

Report success, the final application URL, and explicitly state "Application ID: [ID]" (where [ID] is the actual ID).

END.
"""
