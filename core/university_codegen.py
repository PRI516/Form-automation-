"""
university_codegen.py
---------------------
Auto-generates a new university module (prompts.py, filler.py, payload_schema.json,
__init__.py) by parsing a Chrome DevTools Recorder JSON export.

Called from the import-recording API endpoint:
    POST /api/v1/selectors/import-recording/{university_code}

The generated folder lives at:
    universities/<university_code>/
        __init__.py
        prompts.py
        filler.py
        payload_schema.json
"""

import json
import os
import re
import textwrap
from collections import OrderedDict
from pathlib import Path
from typing import Optional

# ── ROOT OF THE PROJECT ──────────────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).parent.parent  # c:/applystack-new


# ════════════════════════════════════════════════════════════════════════════
# STEP 1 — PARSE RECORDING → structured field map
# ════════════════════════════════════════════════════════════════════════════

# Generic junk set (applies to all universities)
_JUNK_NAMES = {
    "search", "next", "back", "submit", "yes", "no", "accept", "cancel",
    "continue", "save", "ok", "close", "done", "previous",
    "option", "paragraph", "role_option", "role_paragraph",
}

# Patterns that look like dropdown option values, not field names
_JUNK_PATTERNS = [
    r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",  # month-year options
    r"^india_",          # geographic options
    r"^uk_",
    r"^us_",
]


def _get_best_selector(selectors: list) -> str:
    flat = [s for g in selectors for s in (g if isinstance(g, list) else [g])]
    for s in flat:
        if str(s).startswith("aria/"):
            return str(s)
    for s in flat:
        if str(s).startswith("text/"):
            return str(s)
    return str(flat[0]) if flat else ""


def _aria_label(selector: str) -> str:
    if selector.startswith("aria/"):
        return selector[5:].strip()
    if selector.startswith("text/"):
        return selector[5:].strip()
    return ""


def _to_snake(label: str) -> str:
    name = re.sub(r"[^A-Za-z0-9\s]", " ", label)
    name = re.sub(r"\s+", "_", name.strip()).lower()
    name = re.sub(r"_+", "_", name)
    return name.strip("_")


def _is_junk(name: str) -> bool:
    if not name:
        return True
    if name.lower() in _JUNK_NAMES:
        return True
    if re.match(r"^block_", name):
        return True
    if "role" in name:
        return True
    for pat in _JUNK_PATTERNS:
        if re.match(pat, name.lower()):
            return True
    return False


def _is_next_click(selector: str) -> bool:
    return selector.lower() in {"aria/next", "text/next"}


def _is_file_upload(step: dict) -> bool:
    value = str(step.get("value", ""))
    return step.get("type") == "change" and value.startswith("C:\\fakepath\\")


def parse_recording_to_field_map(
    recording: dict,
    form_url: Optional[str] = None,
) -> dict:
    """
    Walk a Chrome Recorder JSON and return:
    {
        "form_url": str,
        "pages": OrderedDict{
            "page_1_<name>": {
                "fields": OrderedDict{ field_key: sample_value },
                "file_uploads": OrderedDict{ slot_key: "" }   # only if uploads found
            },
            ...
        },
        "upload_slots": [ field_key, ... ]   # ordered list of upload slot keys
    }
    """
    steps = recording.get("steps", [])

    # Detect form URL from navigate step
    if not form_url:
        for step in steps:
            if step.get("type") == "navigate":
                form_url = step.get("url", "")
                break

    # Page names will be inferred as page_1, page_2, … unless we detect
    # "Next" button clicks which increment the counter.
    page_idx = 0
    pages: "OrderedDict[str, dict]" = OrderedDict()

    def _page_key() -> str:
        return f"page_{page_idx + 1}"

    def _ensure_page(key: str):
        if key not in pages:
            pages[key] = {"fields": OrderedDict(), "file_uploads": OrderedDict()}

    upload_slot_idx = 0
    upload_slot_keys: list[str] = []

    for step in steps:
        step_type = step.get("type", "")
        selectors = step.get("selectors", [])
        value     = step.get("value", "")

        if step_type not in ("change", "click"):
            continue
        if not selectors:
            continue

        best = _get_best_selector(selectors)
        if not best:
            continue

        # ── PAGE BOUNDARY ─────────────────────────────────────────────────────
        if step_type == "click" and _is_next_click(best):
            page_idx += 1
            continue

        pk = _page_key()
        _ensure_page(pk)

        # ── FILE UPLOAD ───────────────────────────────────────────────────────
        if _is_file_upload(step):
            slot_key = f"file_{upload_slot_idx + 1}"
            # Try to derive a friendlier name from aria label near the upload
            label = _aria_label(best)
            if label:
                candidate = _to_snake(label)
                if not _is_junk(candidate):
                    slot_key = candidate
            pages[pk]["file_uploads"][slot_key] = ""
            upload_slot_keys.append(slot_key)
            upload_slot_idx += 1
            continue

        # ── FIELD KEY ─────────────────────────────────────────────────────────
        label     = _aria_label(best)
        field_key = _to_snake(label) if label else None

        if not field_key or _is_junk(field_key):
            continue

        # Final value wins (handles intermediate keystroke events)
        sample = str(value)[:120] if value else ""
        pages[pk]["fields"][field_key] = sample

    return {
        "form_url":     form_url or "",
        "pages":        pages,
        "upload_slots": upload_slot_keys,
    }


# ════════════════════════════════════════════════════════════════════════════
# STEP 2 — BUILD PAYLOAD SCHEMA JSON
# ════════════════════════════════════════════════════════════════════════════

def build_payload_schema(field_map: dict, university_code: str) -> dict:
    """
    Returns a dict that, when JSON-serialised, is the payload_schema.json:
    { "page_1_...": { "field_key": "", ..., "file_uploads": { ... } }, ... }
    """
    schema: dict = {}
    for page_key, page_data in field_map["pages"].items():
        page_schema: dict = {}
        for fk in page_data["fields"]:
            page_schema[fk] = ""
        if page_data["file_uploads"]:
            page_schema["file_uploads"] = {k: "" for k in page_data["file_uploads"]}
        schema[page_key] = page_schema
    return schema


# ════════════════════════════════════════════════════════════════════════════
# STEP 3 — GENERATE prompts.py
# ════════════════════════════════════════════════════════════════════════════

def _title_case(s: str) -> str:
    return s.replace("_", " ").title()


def _build_ai_context(field_map: dict, university_code: str, university_display_name: str) -> str:
    """
    Build a structured plain-text context block to send to Gemini,
    describing the detected pages, field names, sample values, and upload slots.
    """
    uc   = university_code
    disp = university_display_name
    url  = field_map["form_url"]

    lines = [
        f"University: {disp}",
        f"Code: {uc}",
        f"Form URL: {url}",
        "",
        "Pages and fields detected from the Chrome Recorder recording:",
    ]

    for page_key, page_data in field_map["pages"].items():
        lines.append(f"\n  {page_key}:")
        for fk, sample in page_data["fields"].items():
            sample_str = f" (sample recorded value: '{sample}')" if sample else ""
            lines.append(f"    - {fk}{sample_str}")
        if page_data["file_uploads"]:
            lines.append(f"    File upload slots (handled by Playwright, NOT the AI agent):")
            for fk in page_data["file_uploads"]:
                lines.append(f"      - {fk}")

    if field_map["upload_slots"]:
        lines.append(f"\nUpload slot order: {', '.join(field_map['upload_slots'])}")

    return "\n".join(lines)


def generate_prompts_py_via_ai(
    field_map: dict,
    university_code: str,
    university_display_name: str,
) -> str:
    """
    Calls Gemini to write a production-quality prompts.py.
    Returns the full Python source code as a string.
    Falls back to generate_prompts_py() if the API call fails.
    """
    func_name = f"get_{university_code}_prompt"
    context   = _build_ai_context(field_map, university_code, university_display_name)

    # Build the per-page variable extraction code (deterministic, not AI-generated)
    var_lines = []
    for page_key, page_data in field_map["pages"].items():
        var_lines.append(f"    # {_title_case(page_key)}")
        var_lines.append(f'    {page_key} = data.get("{page_key}", {{}})')
        for fk in page_data["fields"]:
            var_lines.append(f'    {fk:<38} = {page_key}.get("{fk}", "")')
        if page_data["file_uploads"]:
            for fk in page_data["file_uploads"]:
                var_lines.append(
                    f'    {fk:<38} = {page_key}.get("file_uploads", {{}}).get("{fk}", "")'
                )
        var_lines.append("")
    var_block = "\n".join(var_lines)

    # All field variable names — passed to Gemini so it can reference them correctly
    all_field_vars = []
    for page_data in field_map["pages"].values():
        all_field_vars.extend(page_data["fields"].keys())

    prompt = f"""You are an expert Python developer writing code for an AI browser-automation agent.

Your task: Write the BODY of a Python f-string (everything INSIDE the triple-quoted return value)
for a function called `{func_name}` that will be used to fill out a university application form.

Here is the context about the university and form:
{context}

The Python function signature and variable extraction are already written — do NOT repeat them.
Only write the content of the f-string return value.

Available Python variables you can reference with {{variable_name}} in the f-string:
{chr(10).join(f'  - {{{v}}}' for v in all_field_vars)}

Requirements for the prompt body you write:
1. Start with CRITICAL RULES section:
   - NEVER use go_back or navigate away
   - NEVER re-navigate to the URL mid-process
   - Once Next succeeds, move forward only
   - Do NOT upload files manually - handled externally by Playwright
   - MANDATORY: BEFORE TYPING INTO ANY FIELD, look at its current value first. If it ALREADY
     contains the correct value, DO NOT click it, DO NOT clear it, DO NOT retype it. SKIP IT COMPLETELY.

2. DROPDOWN RULES section:
   - After typing in dropdown search, list filters - click the FIRST matching role=option immediately
   - Do NOT scroll inside dropdown more than once
   - Click by matching text content, not by index

3. TASK line: "Fill {university_display_name} application form."
4. Open: {field_map['form_url']}

5. For EACH page (numbered PAGE 1, PAGE 2, etc.), write clear step-by-step instructions:
   - For text input fields: "If already {{field_var}}, SKIP. Otherwise type {{field_var}}"
   - For dropdown fields: "Click dropdown button, type {{field_var}} in search, click matching option"
   - If a page has file uploads, add: "Files are uploaded automatically. Do NOT upload manually."
   - End each page section with: "Click Next" (except last page which has Submit)

6. End with: SUCCESS: Confirmation / Thank You message appears.

IMPORTANT: Only output the raw string content (no triple quotes, no def statement, no variable assignments).
Use {{variable_name}} syntax to reference variables. All text should be ready to paste directly as the
body of an f-string."""

    try:
        import os
        import google.generativeai as genai

        api_key = (
            os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
        )
        if not api_key:
            raise RuntimeError("No GEMINI_API_KEY found in environment")

        genai.configure(api_key=api_key)
        model  = genai.GenerativeModel("gemini-2.5-flash")
        resp   = model.generate_content(prompt)
        body   = resp.text.strip()

        # Strip markdown code fences if Gemini wrapped its output
        if body.startswith("```"):
            body = "\n".join(
                line for line in body.splitlines()
                if not line.startswith("```")
            ).strip()

        # Assemble the full prompts.py file
        module_docstring = (
            f'"""{university_display_name} Application Form.\n'
            f"University Key: {university_code}\n"
            f'Form URL: {field_map["form_url"]}\n'
            f'(prompt body generated by Gemini AI)\n'
            f'"""'
        )

        full_code = (
            module_docstring
            + "\n\n\n"
            + f"def {func_name}(data: dict) -> str:"
            + '\n    """AI-generated prompt for '
            + university_display_name
            + '."""\n'
            + var_block
            + "\n    return f\"\"\"\n"
            + body
            + "\n    \"\"\""
            + "\n"
        )
        print(f"[Codegen] AI-generated prompt for '{university_code}' ({len(body)} chars)")
        return full_code

    except Exception as e:
        print(f"[Codegen] AI prompt generation failed: {e} — falling back to template")
        return generate_prompts_py(field_map, university_code, university_display_name)


def generate_prompts_py(
    field_map: dict,
    university_code: str,
    university_display_name: str,
) -> str:
    """Template-based fallback generator for prompts.py."""
    func_name = f"get_{university_code}_prompt"

    lines = [
        '"""',
        f"{university_display_name} Application Form.",
        f"University Key: {university_code}",
        f'Form URL: {field_map["form_url"]}',
        '"""',
        "",
        "",
        f"def {func_name}(data: dict) -> str:",
        f'    """Generate deterministic task prompt for {university_display_name}."""',
        "",
    ]

    for page_key, page_data in field_map["pages"].items():
        lines.append(f"    # {_title_case(page_key)}")
        lines.append(f'    {page_key} = data.get("{page_key}", {{}})')
        for fk in page_data["fields"]:
            lines.append(f'    {fk:<38} = {page_key}.get("{fk}", "")')
        if page_data["file_uploads"]:
            for fk in page_data["file_uploads"]:
                lines.append(f'    {fk:<38} = {page_key}.get("file_uploads", {{}}).get("{fk}", "")')
        lines.append("")

    lines.append("    return f\"\"\"")
    lines.append(" CRITICAL RULES:")
    lines.append("1. NEVER use go_back or navigate away — resets the entire form")
    lines.append("2. NEVER re-navigate to the URL mid-process")
    lines.append('3. Once "Next" succeeds, move forward only')
    lines.append("4. Do NOT upload files manually — handled externally")
    lines.append("5. *** BEFORE TYPING ANY FIELD: check its current value first.")
    lines.append("   If it already contains the correct value, SKIP IT. ***")
    lines.append("")
    lines.append(" DROPDOWN RULES:")
    lines.append("- After typing in a dropdown search box the list filters — click the first matching option")
    lines.append("- Do NOT click by index, click by matching text content")
    lines.append("")
    lines.append(f"TASK: Fill {university_display_name} application form.")
    lines.append(f'Open: {field_map["form_url"]}')
    lines.append("")

    page_num = 0
    for page_key, page_data in field_map["pages"].items():
        page_num += 1
        lines.append("=" * 50)
        lines.append(f"PAGE {page_num} — {_title_case(page_key)}")
        lines.append("=" * 50)
        step_num = 1
        for fk in page_data["fields"]:
            lines.append(f"{step_num}. {_title_case(fk).upper()} → {{{fk}}}")
            step_num += 1
        if page_data["file_uploads"]:
            lines.append(f"{step_num}. File uploads are handled automatically. Do NOT upload manually.")
            step_num += 1
        lines.append(f"{step_num}. Click Next")
        lines.append("")

    lines.append('SUCCESS: Confirmation / "Thank You" message appears.')
    lines.append('"""')

    return "\n".join(lines) + "\n"


# ════════════════════════════════════════════════════════════════════════════
# STEP 4 — GENERATE filler.py
# ════════════════════════════════════════════════════════════════════════════

def generate_filler_py(
    field_map: dict,
    university_code: str,
    university_display_name: str,
) -> str:
    uc            = university_code
    class_name    = "".join(w.title() for w in uc.split("_")) + "Filler"
    func_name     = f"get_{uc}_prompt"
    module_path   = f"universities.{uc}.prompts"
    upload_slots  = field_map.get("upload_slots", [])

    # Build UPLOAD_SLOTS list literal
    if upload_slots:
        slot_lines = ",\n        ".join(
            f'("{k}", "{_title_case(k).upper()}")'
            for k in upload_slots
        )
        upload_slots_literal = f"[\n        {slot_lines},\n    ]"
    else:
        upload_slots_literal = "[]"

    code = f'''\
from universities.base_filler import BaseUniversityFiller
from {module_path} import {func_name}


class {class_name}(BaseUniversityFiller):
    """
    Form filler for {university_display_name}.
    Auto-generated by ApplyStack university_codegen.
    AI agent fills text/dropdown fields; Playwright handles file uploads.

    Payload schema: universities/{uc}/payload_schema.json
    """

    university_name = "{university_display_name}"
    university_code = "{uc}"
    login_url = "{field_map["form_url"]}"

    UPLOAD_SLOTS = {upload_slots_literal}

    # ── PROMPT ────────────────────────────────────────────────────────────────

    def get_task_prompt(self, data: dict) -> str:
        local_paths = data.get("_local_file_paths", [])
        if local_paths:
            import os
            # Map S3 filenames to local paths for any page with file_uploads
            local_lookup = {{os.path.basename(p): p for p in local_paths}}
            for page_key in data:
                page = data.get(page_key, {{}})
                if isinstance(page, dict) and "file_uploads" in page:
                    for fk, remote in page["file_uploads"].items():
                        if remote:
                            fname = os.path.basename(remote)
                            if fname in local_lookup:
                                page["file_uploads"][fk] = local_lookup[fname]
        return {func_name}(data)

    def get_available_file_paths(self, data: dict) -> list[str]:
        # File uploads handled via Playwright, not the AI agent
        return []

    # ── FILE HELPERS ──────────────────────────────────────────────────────────

    def _extract_raw_file_paths(self, data: dict) -> list[str]:
        paths = []
        for page_key in data:
            page = data.get(page_key, {{}})
            if isinstance(page, dict):
                for path in page.get("file_uploads", {{}}).values():
                    if path:
                        paths.append(path.lstrip("/"))
        return paths

    async def _download_s3_files(self, data: dict, job_id: str) -> list[str]:
        from core.s3_downloader import s3_downloader
        all_files = {{}}
        for page_key in data:
            page = data.get(page_key, {{}})
            if isinstance(page, dict):
                for k, v in page.get("file_uploads", {{}}).items():
                    if v:
                        all_files[k] = v.lstrip("/")
        if not all_files:
            return []
        return await s3_downloader.download_all({{"files": all_files}}, job_id)

    def _build_file_mapping(self, data: dict) -> dict:
        """Build mapping of upload_slot_key -> local_file_path."""
        import os
        local_paths = data.get("_local_file_paths", [])
        mapping = {{}}
        if not local_paths:
            return mapping
        local_lookup = {{os.path.basename(p): os.path.abspath(p) for p in local_paths if p}}
        for page_key in data:
            page = data.get(page_key, {{}})
            if not isinstance(page, dict):
                continue
            for fk, remote in page.get("file_uploads", {{}}).items():
                if not remote:
                    continue
                fname = os.path.basename(remote)
                if fname in local_lookup and os.path.isfile(local_lookup[fname]):
                    mapping[fk] = local_lookup[fname]
                else:
                    prefix = fname.split("-")[0]
                    for ln, lp in local_lookup.items():
                        if ln.startswith(prefix):
                            mapping[fk] = lp
                            break
        return mapping

    # ── PLAYWRIGHT UPLOAD ─────────────────────────────────────────────────────

    async def _playwright_upload_files(self, page, file_mapping: dict, job_id: str) -> dict:
        """Upload files using label-based DOM matching."""
        import asyncio, os, json, base64
        from core.database import log as db_log

        results = {{}}
        print("\\n" + "="*60)
        print("[Playwright] Starting file uploads (label-based)...")
        print(f"[Playwright] Files: {{list(file_mapping.keys())}}")
        print("="*60 + "\\n")

        label_js = """
            () => {{
                const inputs = document.querySelectorAll(\\'input[type="file"]\\');
                const map = {{}};
                inputs.forEach((el, i) => {{
                    let t = \\'\\';
                    if (el.id) {{
                        const lb = document.querySelector(`label[for="${{el.id}}"]`);
                        if (lb) t = lb.innerText.trim();
                    }}
                    if (!t) {{
                        let p = el.parentElement;
                        for (let d = 0; d < 5 && p; d++) {{
                            const lb = p.querySelector(\\'label\\');
                            if (lb) {{ t = lb.innerText.trim(); break; }}
                            p = p.parentElement;
                        }}
                    }}
                    if (!t) t = el.getAttribute(\\'aria-label\\') || el.getAttribute(\\'name\\') || \\'\\';
                    if (t) map[t.toUpperCase()] = i;
                }});
                return JSON.stringify(map);
            }}
        """

        try:
            raw = await page.evaluate(label_js)
            lbl2idx = json.loads(raw) if isinstance(raw, str) else raw
            print(f"[Playwright] Label map: {{lbl2idx}}")
        except Exception as e:
            print(f"[Playwright] Label map error: {{e}}")
            lbl2idx = {{}}

        def find_idx(target: str) -> int:
            t = target.upper()
            if t in lbl2idx:
                return lbl2idx[t]
            tc = t.replace("(","").replace(")","").replace("-"," ")
            for lbl, idx in lbl2idx.items():
                lc = lbl.replace("(","").replace(")","").replace("-"," ")
                if tc in lc or lc in tc or (set(tc.split()) & set(lc.split())):
                    return idx
            return -1

        for fk, lbl in reversed(self.UPLOAD_SLOTS):
            fp = file_mapping.get(fk)
            if not fp:
                results[fk] = "skipped"; continue
            if not os.path.isfile(fp):
                results[fk] = "file_not_found"; continue
            idx = find_idx(lbl)
            if idx == -1:
                print(f"[Playwright] No slot for {{lbl}}. Available: {{list(lbl2idx.keys())}}")
                results[fk] = "no_matching_slot"; continue

            fname = os.path.basename(fp)
            uploaded = False

            try:
                inputs = await page.locator(\\'input[type="file"]\\').all()
                if idx < len(inputs):
                    await inputs[idx].set_input_files(fp)
                    results[fk] = "success"; uploaded = True
                    await db_log(job_id, f"Uploaded {{fk}} slot {{idx}}")
                    await asyncio.sleep(2)
            except Exception as e1:
                print(f"[Playwright] locator failed: {{e1}}")

            if not uploaded:
                try:
                    await page.locator(\\'input[type="file"]\\').nth(idx).set_input_files(fp)
                    results[fk] = "success"; uploaded = True
                    await db_log(job_id, f"Uploaded {{fk}} slot {{idx}}")
                    await asyncio.sleep(2)
                except Exception as e2:
                    print(f"[Playwright] nth failed: {{e2}}")

            if not uploaded:
                results[fk] = "failed"
                print(f"[Playwright] {{fk}} all methods failed")

        ok = sum(1 for v in results.values() if v == "success")
        tot = sum(1 for v in results.values() if v != "skipped")
        print(f"\\n[Playwright] {{ok}}/{{tot}} uploaded")
        await db_log(job_id, f"Uploads: {{ok}}/{{tot}}")
        return results

    # ── RUN ───────────────────────────────────────────────────────────────────

    async def run(self, data: dict) -> dict:
        from browser_use import Agent, Browser
        from universities.prompt_strategies import load_profile, update_profile
        from core.screenshot import ScreenshotManager
        from core.database import log as db_log
        from core.fast_track_runner import FastTrackRunner
        import asyncio, uuid, os

        job_id = data.get("job_id", str(uuid.uuid4()))
        sm     = ScreenshotManager(job_id=job_id, university=self.university_name)

        runner = FastTrackRunner(university_code=self.university_code, headless=False)
        has_ft = await runner.load_selectors()
        if has_ft:
            runner.map_payload_to_selectors(data)

        raw_paths = self._extract_raw_file_paths(data)
        uses_s3   = any(self._is_s3_key(p) for p in raw_paths)
        if uses_s3:
            print(f"[{{self.university_name}}] Downloading S3 files...")
            local_paths = await self._download_s3_files(data, job_id)
            data["_local_file_paths"] = local_paths
        file_mapping = self._build_file_mapping(data)

        try:
            from browser_use import ChatGoogleGemini as LLM
        except ImportError:
            from browser_use import ChatGoogle as LLM
        try:
            llm = LLM(model="gemini-2.5-flash")
        except Exception as e:
            if uses_s3: self._cleanup_s3_files(job_id)
            return {{"error": str(e), "success": False}}

        os.environ["WATCHDOG_TIMEOUT"] = "120"

        async def execute_run(task: str):
            files_done = False
            upload_res = {{}}
            p3_shot    = False

            browser = Browser(
                cross_origin_iframes=True, headless=False,
                minimum_wait_page_load_time=0.5,
                wait_for_network_idle_page_load_time=0.0,
                disable_security=True,
            )

            async def noop_loop():
                while True: await asyncio.sleep(3600)

            async def on_step(bss, mo, n):
                nonlocal files_done, upload_res, p3_shot
                if files_done or not self.UPLOAD_SLOTS:
                    return
                try:
                    pg = await browser.get_current_page()
                    txt = (await pg.evaluate("() => document.body.innerText || ''") or "").lower()
                    # Trigger uploads when we detect file-upload page keywords
                    slot_labels = [lbl.lower() for _, lbl in self.UPLOAD_SLOTS]
                    if not any(kw in txt for kw in slot_labels[:2]):
                        return
                    if not p3_shot:
                        p3_shot = True
                        await sm.capture(pg, label="upload_page_reached")
                    files_done = True
                    await asyncio.sleep(1)
                    upload_res = await self._playwright_upload_files(pg, file_mapping, job_id)
                    await sm.capture(pg, label="files_uploaded")
                except Exception as e:
                    print(f"[StepCB] {{e}}")

            agent = Agent(task=task, llm=llm, browser=browser,
                          register_new_step_callback=on_step)

            orig_step = agent.step
            async def _ft_step(si=None):
                if has_ft:
                    try:
                        cdp = getattr(browser, "cdp_url", None) or getattr(
                            getattr(browser, "browser_profile", object()), "cdp_url", None)
                        if cdp:
                            rpt = await runner.execute_on_cdp_url(data=data, cdp_url=cdp, target_url="")
                            if getattr(rpt, "fields_filled", 0) > 0:
                                await asyncio.sleep(4)
                                if hasattr(agent, "browser_session"):
                                    object.__setattr__(agent.browser_session, "_cached_browser_state_summary", None)
                    except Exception as e:
                        print(f"[FastTrack] {{e}}")
                return await orig_step(si)
            agent.step = _ft_step

            await db_log(job_id, "Agent started")
            loop_task = asyncio.create_task(noop_loop())
            try:
                history = await agent.run()
            finally:
                loop_task.cancel()
                try: await loop_task
                except asyncio.CancelledError: pass

            res = history.final_result()
            if upload_res:
                res = f"{{res}}\\n\\nUploads: {{upload_res}}"
            try: await sm.capture_from_browser(browser, label="final_state")
            except Exception: pass
            try: await browser.close()
            except Exception: pass
            return res

        print("[Filler] Generating prompt...")
        try:
            task = self.get_task_prompt(data)
        except Exception as e:
            if uses_s3: self._cleanup_s3_files(job_id)
            return {{"university": self.university_name, "success": False, "error": str(e)}}

        print("[Filler] Starting run...")
        try:
            result = await execute_run(task)
        except Exception as e:
            import traceback; traceback.print_exc()
            if uses_s3: self._cleanup_s3_files(job_id)
            return {{"university": self.university_name, "success": False, "error": str(e)}}

        success = result is not None and "success" in str(result).lower()

        if not success and self.university_code:
            prof = load_profile(self.university_code)
            if prof.get("dropdown_strategy", "standard") == "standard":
                update_profile(self.university_code, {{"dropdown_strategy": "non_filtering"}})
                retry = await execute_run(self.get_task_prompt(data))
                if retry:
                    result, success = retry, True
                else:
                    update_profile(self.university_code, {{"dropdown_strategy": "standard"}})

        if uses_s3:
            self._cleanup_s3_files(job_id)

        return {{
            "university":  self.university_name,
            "success":     success,
            "summary":     result or "No result returned",
            "screenshots": sm.get_all(),
        }}
'''
    return code


# ════════════════════════════════════════════════════════════════════════════
# STEP 5 — WRITE FILES TO DISK
# ════════════════════════════════════════════════════════════════════════════

def scaffold_university(
    university_code: str,
    recording: dict,
    form_url: Optional[str] = None,
    university_display_name: Optional[str] = None,
    overwrite: bool = False,
) -> dict:
    """
    Main entry-point called from the API route.

    Returns a dict:
    {
        "created": True/False,
        "university_code": str,
        "folder": str,
        "files": { "prompts.py": path, "filler.py": path, "payload_schema.json": path },
        "field_map": { ... }   ← the parsed field map for reference
    }
    """
    uc = university_code.lower().strip()
    display = university_display_name or uc.replace("_", " ").title()

    folder = _PROJECT_ROOT / "universities" / uc
    folder.mkdir(parents=True, exist_ok=True)

    # Parse recording
    field_map = parse_recording_to_field_map(recording, form_url=form_url)

    if field_map["form_url"] and not form_url:
        form_url = field_map["form_url"]

    # ── payload_schema.json ────────────────────────────────────────────────
    schema_path = folder / "payload_schema.json"
    if overwrite or not schema_path.exists():
        schema = build_payload_schema(field_map, uc)
        schema_path.write_text(
            json.dumps(schema, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    # ── __init__.py ────────────────────────────────────────────────────────
    init_path = folder / "__init__.py"
    if overwrite or not init_path.exists():
        init_path.write_text(f"# {display} filler package\n", encoding="utf-8")

    # ── prompts.py — try AI first, fall back to template ──────────────────
    prompts_path = folder / "prompts.py"
    if overwrite or not prompts_path.exists():
        prompts_code = generate_prompts_py_via_ai(field_map, uc, display)
        prompts_path.write_text(prompts_code, encoding="utf-8")

    # ── filler.py ──────────────────────────────────────────────────────────
    filler_path = folder / "filler.py"
    if overwrite or not filler_path.exists():
        filler_code = generate_filler_py(field_map, uc, display)
        filler_path.write_text(filler_code, encoding="utf-8")

    return {
        "created":         True,
        "university_code": uc,
        "folder":          str(folder),
        "files": {
            "prompts.py":          str(prompts_path),
            "filler.py":           str(filler_path),
            "payload_schema.json": str(schema_path),
            "__init__.py":         str(init_path),
        },
        "pages_detected": list(field_map["pages"].keys()),
        "upload_slots":   field_map["upload_slots"],
        "form_url":       field_map["form_url"],
    }
