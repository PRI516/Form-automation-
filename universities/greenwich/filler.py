import os
from universities.base_filler import BaseUniversityFiller
from universities.greenwich.prompts import get_greenwich_prompt


class GreenwichFiller(BaseUniversityFiller):
    """Form filler for University of Greenwich applications."""

    university_name = "University of Greenwich"
    university_code = "greenwich"
    login_url = "https://greenwich.vasuniverse.com/applications/new"

    def get_task_prompt(self, data: dict) -> str:
        """Generate the Greenwich-specific task prompt."""
        username, password = self.get_credentials(data)
        return get_greenwich_prompt(data, username, password)

    def get_available_file_paths(self, data: dict) -> list[str]:
        """
        Extract LOCAL file paths from application data.
        We handle document uploads via Playwright, so we return an empty list here
        to prevent the browser-use agent from attempting to upload files itself.
        """
        return []

    def _extract_raw_file_paths(self, data: dict) -> list[str]:
        paths = []

        # mandatory documents
        for doc in data.get("mandatory_documents", []):
            path = doc.get("file_path")
            if path:
                paths.append(path.lstrip("/"))

        # other documents
        for doc in data.get("other_documents", []):
            path = doc.get("file_path")
            if path:
                paths.append(path.lstrip("/"))

        return paths

    async def _download_s3_files(self, data: dict, job_id: str) -> list[str]:
        from core.s3_downloader import s3_downloader

        file_map = {}

        # mandatory documents
        for doc in data.get("mandatory_documents", []):
            if path := doc.get("file_path"):
                file_map[doc.get("document_name", "mandatory")] = path.lstrip("/")

        # other / optional documents
        for section_key in ("other_documents", "optional_documents"):
            for doc in data.get(section_key, []):
                if path := doc.get("file_path"):
                    file_map[doc.get("document_name", "other")] = path.lstrip("/")

        if not file_map:
            return []

        # download from S3
        local_paths = await s3_downloader.download_all({"files": file_map}, job_id)

        # store local paths so _upload_documents_with_playwright() can use them
        data["_local_file_paths"] = local_paths
        return local_paths

    async def _upload_documents_with_playwright(self, page, data: dict, job_id: str) -> dict:
        """
        Uses Playwright directly to upload documents on Page 3 (/documents).

        The Greenwich portal uses Angular Material with this exact structure per row:
            <mat-label>Document Name *</mat-label>
            <input type="file" hidden>          ← hidden, cannot use set_input_files directly
            <button>select a file to upload</button>  ← must click this to open file chooser

        Strategy:
          1. Build a map of mat-label text → row index from the live DOM.
          2. For each document, find its row by matching the mat-label text.
          3. Click the "select a file to upload" button in that row to open the
             native file chooser, then set the file path via Playwright's
             expect_file_chooser context manager.
          4. Fall back to direct set_input_files on the hidden input (works in
             some Playwright versions that bypass Angular change detection).
          5. Save only when at least one file was uploaded successfully.
        """
        import json
        import base64
        import os
        from core.database import log as db_log

        uploaded = []
        failed   = []

        local_file_paths = data.get("_local_file_paths", [])
        mandatory_docs   = data.get("mandatory_documents", [])
        other_docs       = data.get("other_documents", [])
        all_docs         = list(mandatory_docs) + list(other_docs)

        # ── Build document_name → local path map ────────────────────────────
        path_map: dict[str, str] = {}
        for doc in all_docs:
            name     = doc.get("document_name", "")
            raw_path = doc.get("file_path", "")
            filename = os.path.basename(raw_path)

            matched = next(
                (p for p in local_file_paths if os.path.basename(p) == filename),
                None,
            )
            if matched and os.path.exists(matched):
                path_map[name] = matched
            elif raw_path and os.path.exists(raw_path):
                path_map[name] = raw_path

        if not path_map:
            print("[PlaywrightUpload] No valid local files to upload.")
            return {
                "success": False,
                "uploaded": [],
                "failed": [d.get("document_name") for d in all_docs],
            }

        print(f"\n[PlaywrightUpload] Starting uploads for {len(path_map)} document(s)...")

        # ── STEP 1: Scrape ALL mat-label texts from the live page ────────────
        # The DOM structure is:
        #   .document-row
        #     mat-label  ← label text lives here (NOT <label>)
        #     div
        #       input[type=file][hidden]
        #       button   ← "select a file to upload"
        #
        # We collect every mat-label so we can fuzzy-match doc names to rows.
        mat_label_js = """
            () => {
                const rows = document.querySelectorAll('.document-row');
                const result = [];
                rows.forEach((row, rowIndex) => {
                    const matLabel = row.querySelector('mat-label');
                    const btn      = row.querySelector('button');
                    const input    = row.querySelector('input[type="file"]');
                    result.push({
                        rowIndex : rowIndex,
                        labelText: matLabel ? matLabel.innerText.trim() : '',
                        hasButton: !!btn,
                        hasInput : !!input,
                    });
                });
                return JSON.stringify(result);
            }
        """

        row_info = []
        try:
            raw = await page.evaluate(mat_label_js)
            row_info = json.loads(raw) if isinstance(raw, str) else raw
            print(f"[PlaywrightUpload] DOM rows found: {row_info}")
        except Exception as e:
            print(f"[PlaywrightUpload] Row scan failed (will use sequential fallback): {e}")

        # ── STEP 2: Fuzzy matcher — doc_name → row index ────────────────────
        def find_row_index(doc_name: str) -> int:
            """Return the .document-row index whose mat-label best matches doc_name."""
            if not doc_name or not row_info:
                return -1

            target = doc_name.upper().replace("(", "").replace(")", "").replace("-", " ").strip()

            # Pass 1 — exact match after normalisation
            for row in row_info:
                page_label = row.get("labelText", "").upper().replace("(", "").replace(")", "").replace("-", " ").strip()
                # strip trailing asterisk that Angular adds for required fields
                page_label_clean = page_label.rstrip(" *").strip()
                if target == page_label_clean or target == page_label:
                    return row["rowIndex"]

            # Pass 2 — substring match
            for row in row_info:
                page_label = row.get("labelText", "").upper().replace("(", "").replace(")", "").replace("-", " ").strip()
                page_label_clean = page_label.rstrip(" *").strip()
                if target in page_label_clean or page_label_clean in target:
                    return row["rowIndex"]

            # Pass 3 — word overlap
            target_words = set(target.split())
            for row in row_info:
                page_label = row.get("labelText", "").upper().replace("(", "").replace(")", "").replace("-", " ").rstrip(" *").strip()
                page_words = set(page_label.split())
                if target_words and page_words and len(target_words & page_words) >= max(1, len(target_words) // 2):
                    return row["rowIndex"]

            return -1

        # ── STEP 3: Upload each document ─────────────────────────────────────
        async def click_and_set_file(btn_locator, local_path: str) -> bool:
            try:
                async with page.expect_file_chooser(timeout=8000) as fc_info:
                    await btn_locator.click()
                fc = await fc_info.value
                await fc.set_files(local_path)
                await page.wait_for_timeout(2500)
                return True
            except Exception as e:
                print(f"[PlaywrightUpload] File chooser failed: {e}")
                return False
        # Split mandatory docs (have fixed rows) from other_docs (need "Others" row added first)
        mandatory_doc_names = {d.get("document_name", "") for d in mandatory_docs}

        for doc_seq, doc in enumerate(all_docs):
            doc_name   = doc.get("document_name", "")
            local_path = path_map.get(doc_name)
            is_other_doc = doc in other_docs  # True if from other_documents list

            if not local_path:
                print(f"[PlaywrightUpload] SKIP '{doc_name}' — no local file mapped")
                failed.append(doc_name)
                continue

            if not os.path.isfile(local_path):
                print(f"[PlaywrightUpload] SKIP '{doc_name}' — file not found at {local_path}")
                failed.append(doc_name)
                continue

            print(f"\n[PlaywrightUpload] Processing '{doc_name}' (other_doc={is_other_doc}) → {local_path}")

            is_uploaded = False

            # ════════════════════════════════════════════════════════════════
            # SPECIAL FLOW for "other_documents" (e.g. document_name="Others")
            #
            # PAGE STRUCTURE (confirmed from live screenshot):
            #   ┌──────────────────────────────────────────────────────┐
            #   │  Upload other documents (Optional)                   │
            #   │    [Select document ▼]  ← mat-select dropdown FIRST  │
            #   │    (upload button appears ONLY after selection)      │
            #   └──────────────────────────────────────────────────────┘
            #
            # CORRECT FLOW:
            #   1. Click the "Select document" mat-select dropdown
            #   2. Choose the matching option (e.g. "Others")
            #   3. Wait for the upload button to appear (~1.5s)
            #   4. Click upload button → intercept file chooser → set file
            # ════════════════════════════════════════════════════════════════
            if is_other_doc:
                print(f"[PlaywrightUpload] '{doc_name}' is an OTHER document — running dropdown-first flow")

                try:
                    # O1 — locate dropdown
                    target_select = page.locator('mat-select[formcontrolname="document_selector"]').first
                    if await target_select.count() == 0:
                        # fallback: mat-select not inside any .document-row
                        for sel in await page.locator("mat-select").all():
                            try:
                                if not await sel.evaluate("el => !!el.closest('.document-row')"):
                                    target_select = sel
                                    break
                            except Exception:
                                continue

                    if not target_select or await target_select.count() == 0:
                        print(f"[PlaywrightUpload] No dropdown found for '{doc_name}'")
                        failed.append(doc_name)
                        continue

                    # O2 — baseline row count
                    rows_before = await page.locator(".document-row").count()
                    print(f"[PlaywrightUpload] Rows before selection: {rows_before}")

                    # ── Step O3: Select matching option ──────────────────────
                   # O3 — open the CDK overlay
                    print(f"[PlaywrightUpload] Clicking dropdown for '{doc_name}'...")
                    await target_select.click()
                    # Wait until at least one option is visible in the overlay
                    try:
                        await page.wait_for_selector(
                            "mat-option, .mat-option, .mat-mdc-option",
                            state="visible", timeout=5000
                        )
                    except Exception:
                        await page.wait_for_timeout(1500)

                    # O4/O5 — select the matching option
                    # Each mat-option has id="<option name>" exactly (confirmed from live HTML).
                    # Strategy:
                    #   1. Try clicking by id="#<doc_name>" — most reliable
                    #   2. Fuzzy-match doc_name against option ids/texts, click by id
                    #   3. Last resort: click first available option
                   # Read option ids AND texts from the overlay
                    option_data: list[dict] = await page.evaluate("""
                        () => Array.from(
                            document.querySelectorAll('mat-option, .mat-option, .mat-mdc-option')
                        ).map(el => ({
                            id  : el.id || '',
                            text: (el.querySelector('.mat-option-text') || el).innerText.trim()
                        }))
                    """)
                    print(f"[PlaywrightUpload] CDK options: {option_data}")

                    def find_best_option_id(target: str, options: list[dict]) -> str | None:
                        """Return the id of the best-matching option, or None."""
                        t = target.upper().strip()
                        # Pass 1 — exact match on id
                        for o in options:
                            if o["id"].upper().strip() == t:
                                return o["id"]
                        # Pass 2 — exact match on text
                        for o in options:
                            if o["text"].upper().strip() == t:
                                return o["id"]
                        # Pass 3 — target substring of id or text
                        for o in options:
                            if t in o["id"].upper() or t in o["text"].upper():
                                return o["id"]
                        # Pass 4 — id/text substring of target
                        for o in options:
                            s = o["id"].upper().strip() or o["text"].upper().strip()
                            if s and s in t:
                                return o["id"]
                        # Pass 5 — word overlap on text
                        t_words = set(t.split())
                        for o in options:
                            o_words = set(o["text"].upper().split())
                            if t_words and o_words and \
                               len(t_words & o_words) >= max(1, len(t_words) // 2):
                                return o["id"]
                        return None

                    best_id = find_best_option_id(doc_name, option_data)

                    # Try common fallback names if no match found
                    if not best_id:
                        for fb in ["Others", "Other", "Supporting Document", "Additional"]:
                            best_id = find_best_option_id(fb, option_data)
                            if best_id:
                                print(f"[PlaywrightUpload] No match for '{doc_name}', fallback → '{fb}'")
                                break

                    option_selected = False

                    if best_id:
                        print(f"[PlaywrightUpload] Clicking option id='{best_id}' for '{doc_name}'")
                        # Click by id — unambiguous, works regardless of overlay position
                        clicked = await page.evaluate(f"""
                            () => {{
                                const el = document.getElementById({repr(best_id)});
                                if (el) {{ el.click(); return true; }}
                                return false;
                            }}
                        """)
                        if clicked:
                            await page.wait_for_timeout(1500)
                            option_selected = True
                            print(f"[PlaywrightUpload] ✓ Selected id='{best_id}' via JS getElementById")
                        else:
                            # Playwright locator fallback using id
                            loc = page.locator(f"mat-option#{best_id}, #\"{best_id}\"").first
                            if await loc.count() > 0:
                                await loc.click()
                                await page.wait_for_timeout(1500)
                                option_selected = True
                                print(f"[PlaywrightUpload] ✓ Selected id='{best_id}' via locator")

                    # Last resort: click first available option
                    if not option_selected and option_data:
                        first_id = option_data[0]["id"]
                        await page.evaluate(f"""
                            () => {{
                                const el = document.getElementById({repr(first_id)}) ||
                                           document.querySelector('mat-option, .mat-option');
                                if (el) el.click();
                            }}
                        """)
                        await page.wait_for_timeout(1500)
                        option_selected = True
                        print(f"[PlaywrightUpload] Last resort: selected first option '{option_data[0]['text']}'")

                    if not option_selected:
                        print(f"[PlaywrightUpload] ✗ No option selected for '{doc_name}'")
                        failed.append(doc_name)
                        continue

                    # O6 — poll for new .document-row (up to 5 s)
                    print("[PlaywrightUpload] Waiting for new upload row...")
                    for _ in range(10):
                        if await page.locator(".document-row").count() > rows_before:
                            break
                        await page.wait_for_timeout(500)
                    rows_after = await page.locator(".document-row").count()
                    print(f"[PlaywrightUpload] Rows: {rows_before} → {rows_after}")

                    # O7 — click upload button in the NEWLY ADDED (last) row
                    new_row = page.locator(".document-row").last
                    btn     = new_row.locator("button").first

                    if await btn.count() > 0:
                        is_uploaded = await click_and_set_file(btn, local_path)
                        if is_uploaded:
                            print(f"[PlaywrightUpload] ✓ '{doc_name}' — other doc uploaded OK")

                    # Fallback: last hidden file input
                    if not is_uploaded:
                        all_inputs = await page.locator('input[type="file"]').all()
                        if all_inputs:
                            hdl = await all_inputs[-1].element_handle()
                            await page.evaluate("el => el.removeAttribute('hidden')", hdl)
                            await all_inputs[-1].set_input_files(local_path)
                            await page.evaluate(
                                "el => {"
                                "  el.dispatchEvent(new Event('change', {bubbles:true}));"
                                "  el.dispatchEvent(new Event('input',  {bubbles:true}));"
                                "}", hdl
                            )
                            await page.wait_for_timeout(2500)
                            is_uploaded = True
                            print(f"[PlaywrightUpload] ✓ '{doc_name}' — hidden input fallback OK")

                except Exception as e_other:
                    print(f"[PlaywrightUpload] Other doc exception: {e_other}")
                    import traceback; traceback.print_exc()

                if is_uploaded:
                    uploaded.append(doc_name)
                else:
                    failed.append(doc_name)
                    print(f"[PlaywrightUpload] ✗ Could not upload '{doc_name}'")
                continue  # never fall through to mandatory flow

            # ════════════════════════════════════════════════════════════════
            # STANDARD FLOW for mandatory documents (pre-existing rows)
            # ════════════════════════════════════════════════════════════════
            row_idx = find_row_index(doc_name)
            print(f"[PlaywrightUpload] '{doc_name}' → row index {row_idx} | {local_path}")

            # PRIMARY: click button in matched row → file chooser
            if row_idx != -1:
                try:
                    btn = page.locator(".document-row").nth(row_idx).locator("button").first
                    if await btn.count() > 0:
                        is_uploaded = await click_and_set_file(btn, local_path)
                        if is_uploaded:
                            print(f"[PlaywrightUpload] ✓ '{doc_name}' — primary OK")
                except Exception as ep:
                    print(f"[PlaywrightUpload] Primary failed: {ep}")

            # ── FALLBACK A: try every "select a file to upload" button sequentially
            # FALLBACK A: sequential button by position
            if not is_uploaded:
                try:
                    all_btns = await page.locator("button:has-text('select a file')").all()
                    idx = row_idx if row_idx != -1 else doc_seq
                    if idx < len(all_btns):
                        is_uploaded = await click_and_set_file(all_btns[idx], local_path)
                        if is_uploaded:
                            print(f"[PlaywrightUpload] ✓ '{doc_name}' — fallback A OK")
                except Exception as ea:
                    print(f"[PlaywrightUpload] Fallback A failed: {ea}")

            # FALLBACK B: unhide + set_input_files + dispatch events
            if not is_uploaded:
                try:
                    idx = row_idx if row_idx != -1 else doc_seq
                    inputs = await page.locator('input[type="file"]').all()
                    if idx < len(inputs):
                        await page.evaluate(
                            "([i]) => { const el = document.querySelectorAll('input[type=\"file\"]')[i]; if(el) el.removeAttribute('hidden'); }",
                            [idx]
                        )
                        await inputs[idx].set_input_files(local_path)
                        await page.evaluate(
                            "([i]) => { const el = document.querySelectorAll('input[type=\"file\"]')[i]; if(el){ el.dispatchEvent(new Event('change',{bubbles:true})); el.dispatchEvent(new Event('input',{bubbles:true})); } }",
                            [idx]
                        )
                        await page.wait_for_timeout(2500)
                        is_uploaded = True
                        print(f"[PlaywrightUpload] ✓ '{doc_name}' — fallback B OK")
                except Exception as eb:
                    print(f"[PlaywrightUpload] Fallback B failed: {eb}")

            # FALLBACK C: base64 JS injection
            if not is_uploaded:
                try:
                    idx = row_idx if row_idx != -1 else doc_seq
                    with open(local_path, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode()
                    fname = os.path.basename(local_path)
                    res = await page.evaluate("""
                        ([b64, fname, idx]) => {
                            try {
                                const inp = document.querySelectorAll('input[type="file"]')[idx];
                                if (!inp) return {success:false, error:'no input at '+idx};
                                const bytes = Uint8Array.from(atob(b64), c=>c.charCodeAt(0));
                                const file  = new File([bytes], fname, {type:'application/pdf'});
                                const dt    = new DataTransfer();
                                dt.items.add(file);
                                inp.files = dt.files;
                                inp.dispatchEvent(new Event('change',{bubbles:true}));
                                inp.dispatchEvent(new Event('input', {bubbles:true}));
                                return {success:true};
                            } catch(e) { return {success:false, error:e.message}; }
                        }
                    """, [b64, fname, idx])
                    if isinstance(res, str):
                        import json as _j; res = _j.loads(res)
                    if res and res.get("success"):
                        await page.wait_for_timeout(2500)
                        is_uploaded = True
                        print(f"[PlaywrightUpload] ✓ '{doc_name}' — fallback C OK")
                except Exception as ec:
                    print(f"[PlaywrightUpload] Fallback C failed: {ec}")

            if is_uploaded:
                uploaded.append(doc_name)
            else:
                failed.append(doc_name)
                print(f"[PlaywrightUpload] ✗ All methods exhausted for '{doc_name}'")

        # ── STEP 4: Save ONLY when at least one upload succeeded ─────────────
        print(f"\n[PlaywrightUpload] Results — uploaded: {uploaded} | failed: {failed}")

        if uploaded:
            print("[PlaywrightUpload] Clicking Save/Submit...")
            try:
                save_btn = page.locator("button:has-text('Save'), button:has-text('Submit')").first

                if await save_btn.count() > 0:

                    # 📸 Take screenshot BEFORE clicking save
                    try:
                        from core.screenshot import ScreenshotManager
                        await ScreenshotManager.capture(page, label="before_save_click")
                    except Exception as e:
                        print(f"[Screenshot] Pre-save screenshot failed: {e}")
                    await save_btn.click()
                    await page.wait_for_timeout(3000)
                    print("[PlaywrightUpload] Save clicked successfully.")
                else:
                    print("[PlaywrightUpload] Warning: Save/Submit button not found.")
            except Exception as e:
                print(f"[PlaywrightUpload] Save button error: {e}")
            return {"success": len(uploaded) > 0, "uploaded": uploaded, "failed": failed}
        else:
            print("[PlaywrightUpload] No files uploaded — skipping Save to prevent empty submission.")
            return {"success": len(uploaded) > 0, "uploaded": uploaded, "failed": failed}

    async def run(self, data: dict) -> dict:
        """
        Greenwich-specific run implementation with screenshot support.
        """
        from browser_use import Agent, Browser
        from config import GEMINI_MODEL
        from universities.prompt_strategies import load_profile, update_profile
        from core.screenshot import ScreenshotManager
        import asyncio
        import uuid

        job_id = data.get("job_id", str(uuid.uuid4()))
        screenshot_manager = ScreenshotManager(
            job_id=job_id, university=self.university_name
        )

        # ── S3 DOWNLOAD ───────────────────────────────────────────────────────
        raw_paths = self._extract_raw_file_paths(data)
        uses_s3   = any(self._is_s3_key(p) for p in raw_paths)

        if uses_s3:
            print(f"[{self.university_name}] S3 paths detected — downloading documents (job {job_id})...")
            local_paths = await self._download_s3_files(data, job_id)
            if not local_paths:
                print(f"[{self.university_name}] No documents downloaded — uploads will be skipped")
            data["_local_file_paths"] = local_paths
            print(f"[{self.university_name}] {len(local_paths)} file(s) ready for upload")
        else:
            print(f"[{self.university_name}] Local file paths detected — skipping S3 download")

        # ── LLM INIT ──────────────────────────────────────────────────────────
        try:
            from browser_use import ChatGoogleGemini as GeminiLLM
        except ImportError:
            from browser_use import ChatGoogle as GeminiLLM

        print(f"[LLM] Using {GeminiLLM.__name__}, model: gemini-3-flash-preview")
        try:
            llm = GeminiLLM(model="gemini-3-flash-preview")
            print("[LLM] Initialized successfully")
        except Exception as e:
            print(f"[LLM] Initialization Error: {e}")
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"error": f"LLM Init Failed: {e}", "success": False}

        import os
        os.environ["WATCHDOG_TIMEOUT"] = "120"

        # ── CORE EXECUTION ────────────────────────────────────────────────────
        async def execute_run(current_task: str):
            from core.database import save_screenshot as db_save_screenshot
            from core.database import log as db_log

            # Shared state for the step callback
            files_uploaded    = False
            upload_results    = {}
            upload_attempted  = False       # prevents retrying on every step
            page3_screenshot_taken = False
            
            # --- For tracking page completion screenshots
            last_url = ""
            last_screenshot_bytes = None

            print("[Filler] Initializing Browser...")
            try:
                browser = Browser(
                    cross_origin_iframes=True,
                    headless=False,
                    minimum_wait_page_load_time=0.5,
                    wait_for_network_idle_page_load_time=0.0,
                    disable_security=True,
                )
            except Exception as e:
                print(f"[Filler] Browser Init Error: {e}")
                raise

            async def noop_loop():
                while True: await asyncio.sleep(3600)

            # ── STEP CALLBACK ─────────────────────────────────────────────────
            async def on_each_step(browser_state_summary, model_output, n_steps):
                nonlocal files_uploaded, upload_results, upload_attempted, page3_screenshot_taken
                nonlocal last_url, last_screenshot_bytes

                try:
                    # Capture screenshot if the agent is about to click a navigation/submit button
                    output_str = str(model_output).lower()
                    if "click" in output_str and any(k in output_str for k in ("next", "save", "submit")):
                        pg = await browser.get_current_page()
                        if pg:
                            print(f"[Screenshot] Agent is about to click navigation button — capturing filled state...")
                            await screenshot_manager.capture(pg, label=f"before_click_step_{n_steps}")
                except Exception as e:
                    print(f"[Screenshot] Pre-click capture failed: {e}")



                try:
                    # Already successfully uploaded — nothing to do
                    if files_uploaded:
                        return

                    # Already attempted but failed — don't hammer every step
                    if upload_attempted:
                        return

                    page = await browser.get_current_page()

                    # page.url is not available in this browser-use Page wrapper —
                    # use JS to get the current URL instead.
                    try:
                        url = await page.evaluate("() => window.location.href")
                    except Exception:
                        url = ""

                    if "/documents" not in url.lower():
                        return

                    # Screenshot when documents page first appears
                    if not page3_screenshot_taken:
                        page3_screenshot_taken = True
                        try:
                            await screenshot_manager.capture(page, label="page3_reached")
                        except Exception:
                            pass

                    # Wait until file inputs are rendered in the DOM
                    input_count = await page.evaluate(
                        "() => document.querySelectorAll('input[type=\"file\"]').length"
                    )
                    if int(input_count) == 0:
                        print("[StepCallback] Documents page detected but no file inputs yet — waiting...")
                        return

                    # Mark attempt BEFORE awaiting so concurrent steps don't double-trigger
                    upload_attempted = True

                    print(
                        f"\n[Step {n_steps}] Documents page ready "
                        f"({input_count} file input(s)) — starting Playwright uploads\n"
                    )
                    await asyncio.sleep(2)  # brief settle time for Angular bindings

                    upload_results = await self._upload_documents_with_playwright(page, data, job_id)

                    if upload_results.get("uploaded"):
                        # Only mark done when at least one file was uploaded
                        files_uploaded = True
                        print(f"[StepCallback] Upload complete: {upload_results}")
                        try:
                            await screenshot_manager.capture(page, label="files_uploaded")
                        except Exception:
                            pass
                    else:
                        # Reset so it can retry if the agent navigates away and back
                        upload_attempted = False
                        print(f"[StepCallback] Upload returned no successes: {upload_results}")

                except Exception as e:
                    await db_log(job_id, f"Step callback error: {e}", level="ERROR")
                    print(f"[StepCallback] Error: {e}")
                    import traceback
                    traceback.print_exc()

            # ── AGENT SETUP ───────────────────────────────────────────────────
            print("[Filler] Initializing Agent...")
            agent = Agent(
                task=current_task,
                llm=llm,
                browser=browser,
                available_file_paths=self.get_available_file_paths(data),
                use_vision=True,
                register_new_step_callback=on_each_step,
            )

            print("[Filler] Starting Agent Run...")
            await db_log(job_id, "Agent started")

            try:
                history = await agent.run()
            finally:
                pass

            print("[Filler] Agent Run Complete")
            await db_log(job_id, "Agent run complete")

            # ── Capture final state screenshot ────────────────────────────────
            try:
                final_bytes = await browser.take_screenshot()
                if final_bytes:
                    import base64
                    img_data = final_bytes
                    if isinstance(img_data, str):
                        if img_data.startswith('data:image'):
                            img_data = img_data.split(',')[1]
                        img_data = base64.b64decode(img_data)

                    loop      = asyncio.get_event_loop()
                    s3_key    = screenshot_manager._s3_key("final_state")
                    final_url = await loop.run_in_executor(
                        None, screenshot_manager._upload, img_data, s3_key
                    )
                    if final_url:
                        import datetime
                        ts = datetime.datetime.utcnow().isoformat()
                        final_step = len(screenshot_manager.screenshots) + 1
                        screenshot_manager.screenshots.append({
                            "step":   final_step,
                            "label":  "final_state",
                            "s3_url": final_url,
                            "image_bytes": img_data,
                            "timestamp": ts,
                        })
                        # await db_save_screenshot(job_id, final_step, "final_state", final_url)
                        print(f"[Screenshot] Final state captured → {final_url}")
            except Exception as e:
                print(f"[Screenshot] Final state capture failed: {e}")

            result = history.final_result()
            print("[Filler] Agent Run Finished.")
            try:
                pg = await browser.get_current_page()
                if pg:
                    await screenshot_manager.capture(pg, label="final_state")
                    print(f"[Screenshot] Captured final_state")
                else:
                    print(f"[Screenshot] No current page available")
            except Exception as e:
                print(f"[Screenshot] Failed to capture final: {e}")
            return result

        # ── GENERATE PROMPT ───────────────────────────────────────────────────
        print("[Filler] Generating Task Prompt...")
        try:
            task = self.get_task_prompt(data)
            print("[Filler] Prompt Generated Successfully")
        except Exception as e:
            print(f"[Filler] Error Generating Prompt: {e}")
            import traceback
            traceback.print_exc()
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"university": self.university_name, "success": False, "error": str(e)}

        # ── FIRST ATTEMPT ─────────────────────────────────────────────────────
        print("[Filler] Executing Run...")
        try:
            result = await execute_run(task)
        except Exception as e:
            print(f"[Filler] Error During Execution: {e}")
            import traceback
            traceback.print_exc()
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"university": self.university_name, "success": False, "error": str(e)}

        success = result is not None and "SUCCESS" in str(result)

        # ── SELF-CORRECTION LOOP ──────────────────────────────────────────────
        if not success and self.university_code:
            from universities.prompt_strategies import load_profile, update_profile

            current_profile  = load_profile(self.university_code)
            current_strategy = current_profile.get("dropdown_strategy", "standard")

            if current_strategy == "standard":
                print("[Filler] Initial run failed — retrying with 'non_filtering' strategy...")
                update_profile(self.university_code, {"dropdown_strategy": "non_filtering"})

                new_task     = self.get_task_prompt(data)
                retry_result = await execute_run(new_task)

                if retry_result and "SUCCESS" in str(retry_result):
                    print("[Filler] Auto-fix SUCCEEDED — strategy saved.")
                    result  = retry_result
                    success = True
                else:
                    print("[Filler] Auto-fix failed — reverting strategy.")
                    update_profile(self.university_code, {"dropdown_strategy": "standard"})

        # ── CLEANUP ───────────────────────────────────────────────────────────
        if uses_s3:
            self._cleanup_s3_files(job_id)
        
        # ── EXPORT MERGED PDF  ─────────────────────────
        pdf_url = await screenshot_manager.export_pdf()
        print(f"[PDF] PDF URL: {pdf_url}")
        # ───────────────────────────────────────────────────────────

        # ── EXTRACT STUDENT ID ────────────────────────────────────────────────
        student_id = None
        if result:
            import re
            match = re.search(r"Application\s*ID\s*(?:is\s*)?[:\-]?\s*(\d+)", str(result), re.IGNORECASE)
            if match:
                student_id = match.group(1)

        return {
            "university": self.university_name,
            "success": success,
            "student_id": student_id,
            "summary": result or "No result returned",
            "pdf_url": pdf_url,
        }