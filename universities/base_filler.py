from abc import ABC, abstractmethod
from typing import Any
import uuid
from core.guardrails import (
    Guardrails,
    GuardrailConfig,
    GuardrailTermination,
    create_guarded_step_callback,
)
from core.database import log as db_log
from core.enhanced_selector_extractor import EnhancedSelectorExtractor


class BaseUniversityFiller(ABC):
    """
    Abstract base class for university-specific form fillers.
    Each university should implement its own subclass.

    S3 Support (built-in):
    ----------------------
    run() automatically detects whether document paths are S3 keys or local paths.
    If S3 keys are found, it downloads them to a temp directory before the agent runs,
    then cleans up after. Subclasses do NOT need to handle this themselves.

    Payload formats supported:
      New:    data['documentUpload']['files'] = {passport: "s3/key...", cv: "s3/key..."}
      Legacy: data['mandatory_documents']     = [{file_path: "..."}, ...]
              data['other_documents']          = [{file_path: "..."}, ...]
              data['optional_documents']       = [{file_path: "..."}, ...]
    """

    # Override these in subclasses
    university_name: str = "Unknown"
    login_url: str = ""
    university_code: str = ""

    @abstractmethod
    def get_task_prompt(self, data: dict) -> str:
        pass

    @abstractmethod
    def get_available_file_paths(self, data: dict) -> list[str]:
        pass

    def get_credentials(self, data: dict) -> tuple[str, str]:
        creds = data.get('login_credentials', {})
        return (
            creds.get('username', ''),
            creds.get('password', '')
        )

    def _extract_raw_file_paths(self, data: dict) -> list[str]:
        """
        Extract all raw file paths from any supported payload format.
        Used to detect whether paths are S3 keys or local.
        """
        paths = []

        # New format: documentUpload.files dict
        doc_upload = data.get("documentUpload", {})
        if doc_upload:
            for path in doc_upload.get("files", {}).values():
                if path:
                    paths.append(path)
            return paths

        # Legacy format: list-based document sections
        for section_key in ("mandatory_documents", "other_documents", "optional_documents"):
            section = data.get(section_key, [])
            if isinstance(section, list):
                for doc in section:
                    if path := doc.get("file_path"):
                        paths.append(path)

        return paths

    def _is_s3_key(self, path: str) -> bool:
        """
        Detect whether a path is an S3 key rather than a local file path.
        S3 keys look like 'folder/subfolder/file.pdf' with no drive/root prefix.
        """
        if not path:
            return False
        normalized = path.replace("\\", "/")
        if normalized.startswith(("/", "./", "../")):
            return False
        if len(normalized) > 1 and normalized[1] == ":":  # Windows: C:/, D:/
            return False
        return "/" in normalized

    async def _download_s3_files(self, data: dict, job_id: str) -> list[str]:
        """Download all S3 documents to temp dir. Returns list of local paths."""
        from core.s3_downloader import s3_downloader

        # New format
        doc_upload = data.get("documentUpload", {})
        if doc_upload:
            return await s3_downloader.download_all(doc_upload, job_id)

        # Legacy format — build a synthetic files dict
        files = {}
        for section_key in ("mandatory_documents", "other_documents", "optional_documents"):
            section = data.get(section_key, [])
            if isinstance(section, list):
                for doc in section:
                    path = doc.get("file_path", "")
                    if path:
                        doc_name = doc.get(
                            "document_name", path.split("/")[-1])
                        files[doc_name] = path

        if not files:
            return []

        return await s3_downloader.download_all({"files": files}, job_id)

    def _cleanup_s3_files(self, job_id: str):
        from core.s3_downloader import s3_downloader
        s3_downloader.cleanup(job_id)

    async def run(self, data: dict) -> dict:
        """
        Execute the form filling process.
        Automatically handles S3 downloads, cleanup, and GUARDRAILS.
        """
        from browser_use import Agent, Browser, Controller
        from universities.prompt_strategies import load_profile, update_profile, DropdownStrategy
        from core.fast_track_runner import FastTrackRunner
        import os
        import uuid
        os.environ["WATCHDOG_TIMEOUT"] = "60"

        # ── JOB ID ─────────────────────────────────────────────────────────────
        job_id = data.get("job_id", str(uuid.uuid4()))

        # ── GUARDRAILS SETUP ───────────────────────────────────────────────────
        guardrail_config = GuardrailConfig(
            max_steps=50,              # Max steps for normal run
            max_recovery_steps=10,     # Max steps for self-healing retry
            timeout_seconds=300,       # 5 minute timeout
            max_same_url_steps=8,      # Detect stuck on same page
        )
        guardrails = Guardrails(guardrail_config)
        # ───────────────────────────────────────────────────────────────────────

        # ── SELECTOR EXTRACTOR SETUP ───────────────────────────────────────────
        selector_extractor = EnhancedSelectorExtractor(
            university_code=self.university_code,
            job_id=job_id
        )

        # ── FAST-TRACK INTEGRATION SETUP ──────────────────────────────────────
        runner = FastTrackRunner(
            university_code=self.university_code, headless=False)
        has_fast_track = await runner.load_selectors()
        if has_fast_track:
            runner.map_payload_to_selectors(data)

        controller = Controller()

        @controller.action("fill_known_fields")
        async def fill_known_fields(browser: Browser):
            """
            Instantly fills all known, statically mapped fields on the current visible page.
            Call this INSTEAD OF manually typing out basic fields like Name, Email, DOB, etc.
            """
            if not has_fast_track:
                return "No fast-track fields known for this university. Proceed manually."

            try:
                pages = await browser.get_pages()
                if not pages:
                    return "No active page found."
                active_page = pages[-1]  # Get the most recent active page

                report = await runner.execute_on_page(data=data, page=active_page)
                return f"FastTrack Result: {report.result.value}. {report.message}"
            except Exception as e:
                return f"FastTrack Failed: {str(e)}"
        # ───────────────────────────────────────────────────────────────────────

        # ── S3 DOWNLOAD ───────────────────────────────────────────────────────
        raw_paths = self._extract_raw_file_paths(data)
        uses_s3 = any(self._is_s3_key(p) for p in raw_paths)

        if uses_s3:
            print(
                f"[{self.university_name}] S3 paths detected — downloading documents (job {job_id})...")
            local_paths = await self._download_s3_files(data, job_id)
            if not local_paths:
                print(
                    f"[{self.university_name}]  No documents downloaded — uploads will be skipped")
            data["_local_file_paths"] = local_paths
            print(
                f"[{self.university_name}]  {len(local_paths)} file(s) ready for upload")
        else:
            print(
                f"[{self.university_name}] Local file paths detected — skipping S3 download")
        # ─────────────────────────────────────────────────────────────────────

        # Import LLM
        try:
            from browser_use import ChatGoogleGemini as GeminiLLM
        except ImportError:
            from browser_use import ChatGoogle as GeminiLLM

        print(f"[LLM] Using model: gemini-3-flash-preview")
        try:
            llm = GeminiLLM(model='gemini-3-flash-preview')
            print("[LLM] Initialized successfully")
        except Exception as e:
            print(f"[LLM] Initialization Error: {e}")
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"error": f"LLM Init Failed: {e}", "success": False}

        async def execute_run(current_task: str, is_recovery: bool = False):
            """Execute a single run with guardrails."""

            # Reset guardrails for this run
            guardrails.reset(recovery_mode=is_recovery)

            print(
                f"[Filler] Initializing Browser... (recovery_mode={is_recovery})")
            try:
                browser = Browser(
                    headless=os.getenv("HEADLESS", "false").lower() == "true",
                    args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage", "--window-size=1920,1080"],
                )
            except Exception as e:
                print(f"[Filler] Browser Init Error: {e}")
                raise e

            # ── URL getter for guardrails ──────────────────────────────────────
            async def get_current_url():
                try:
                    # browser_use Browser has a method to get current page
                    pages = await browser.get_pages()
                    if pages:
                        return pages[0].url
                except:
                    pass
                return None

            # ── Create guarded callback WITH extraction ────────────────────────
            original_callback = create_guarded_step_callback(
                guardrails=guardrails,
                job_id=job_id,
                db_log_func=db_log,
                get_current_url_func=get_current_url,
            )

            async def step_callback_with_extraction(browser_state, model_output, n_steps):
                # Get current URL
                current_url = None
                try:
                    current_url = await get_current_url()
                except:
                    pass

                # Get the page object for JS injection
                try:
                    pages = await browser.get_pages()
                    if pages:
                        selector_extractor.set_page(pages[0])
                except:
                    pass

                # Detect action type and value from model_output
                actions = getattr(model_output, "action", []) or []

                for action in actions:
                    action_dict = None
                    if hasattr(action, "model_dump"):
                        action_dict = action.model_dump()
                    elif hasattr(action, "__dict__"):
                        action_dict = action.__dict__
                    elif isinstance(action, dict):
                        action_dict = action

                    if action_dict:
                        # Detect action type
                        action_type = None
                        typed_value = None

                        if "input_text" in action_dict or "input" in str(action_dict):
                            action_type = "type"
                            # Try to extract the typed value
                            for key in ["text", "input_text", "value"]:
                                if key in action_dict:
                                    typed_value = action_dict[key]
                                    break

                        elif "click" in str(action_dict):
                            action_type = "click"

                        elif "select" in str(action_dict):
                            action_type = "select"

                        # Capture selector after action
                        if action_type:
                            await selector_extractor.capture_after_action(
                                action_type=action_type,
                                typed_value=typed_value,
                                step_number=n_steps,
                                current_url=current_url
                            )

                # Run guardrails
                await original_callback(browser_state, model_output, n_steps)

            # Use the combined callback
            step_callback = step_callback_with_extraction

            print("[Filler] Initializing Agent...")
            agent = Agent(
                task=current_task,
                llm=llm,
                browser=browser,
                controller=controller,
                available_file_paths=self.get_available_file_paths(data),
                use_vision=True,
                register_new_step_callback=step_callback,
            )

            print(
                f"[Filler] Starting Agent Run (max_steps={guardrails.get_max_steps()})...")
            await db_log(job_id, f"Agent started (max_steps={guardrails.get_max_steps()}, recovery={is_recovery})")

            result = None
            try:
                history = await agent.run()
                result = history.final_result()
                print("[Filler] Agent Run Complete")
                await db_log(job_id, "Agent run completed normally")

            except GuardrailTermination as gt:
                # Guardrails stopped the run
                print(
                    f"[Filler] [STOP] Guardrail terminated: {gt.reason.value}")
                await db_log(job_id, f"Guardrail terminated: {gt.message}", level="ERROR")
                result = None

            except Exception as e:
                print(f"[Filler] Agent error: {e}")
                await db_log(job_id, f"Agent error: {str(e)[:200]}", level="ERROR")
                result = None

            finally:
                # Always log guardrail summary
                summary = guardrails.get_summary()
                print(f"[Filler] Guardrail summary: {summary}")
                await db_log(job_id, f"Run stats: {summary['step_count']} steps, {summary['elapsed_seconds']}s")

                print("[Filler] Closing Browser...")
                await browser.close()

            return result

        # ── SUMMARY INSTRUCTION ────────────────────────────────────────────────
        performance_instruction = (
            "[PERFORMANCE INSTRUCTION]\n"
            "Whenever you arrive at a NEW page on the application form, your VERY FIRST step MUST BE to call the `fill_known_fields` tool.\n"
            "This will instantly auto-fill any basic information (like Name, Address, etc.) so you don't have to waste time doing it manually.\n"
            "After calling it, review the page layout and continue filling whatever fields were missed or skipped, then click Next.\n\n"
        )

        # ── INITIAL RUN ───────────────────────────────────────────────────────
        print("[Filler] Generating Task Prompt...")
        try:
            task = performance_instruction + self.get_task_prompt(data)
            print("[Filler] Prompt Generated Successfully")
        except Exception as e:
            print(f"[Filler]  Error Generating Prompt: {e}")
            import traceback
            traceback.print_exc()
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"university": self.university_name, "success": False, "error": str(e)}

        print("[Filler] Executing Run...")
        try:
            result = await execute_run(task, is_recovery=False)
        except Exception as e:
            print(f"[Filler]  Error During Execution: {e}")
            import traceback
            traceback.print_exc()
            if uses_s3:
                self._cleanup_s3_files(job_id)
            return {"university": self.university_name, "success": False, "error": str(e)}

        success = result is not None

        # ── SELF-CORRECTION LOOP (with reduced steps) ──────────────────────────
        if not success and self.university_code:
            current_profile = load_profile(self.university_code)
            current_strategy = current_profile.get(
                "dropdown_strategy", "standard")

            if current_strategy == "standard":
                print(
                    f" Initial run failed for {self.university_name}. Attempting AUTO-FIX with 'non_filtering' strategy...")
                await db_log(job_id, "Attempting recovery with non_filtering strategy...")
                update_profile(self.university_code, {
                               "dropdown_strategy": "non_filtering"})

                new_task = performance_instruction + self.get_task_prompt(data)
                print(
                    " Retrying with robust strategy (RECOVERY MODE - reduced steps)...")

                # Recovery run has fewer steps allowed
                retry_result = await execute_run(new_task, is_recovery=True)

                if retry_result:
                    print(
                        f" Auto-fix SUCCEEDED! Learning saved: {self.university_name} -> non_filtering")
                    await db_log(job_id, "Recovery succeeded with non_filtering strategy")
                    result = retry_result
                    success = True
                else:
                    print(f" Auto-fix failed. Reverting strategy to standard.")
                    await db_log(job_id, "Recovery failed, reverting strategy", level="ERROR")
                    update_profile(self.university_code, {
                                   "dropdown_strategy": "standard"})
        # ─────────────────────────────────────────────────────────────────────

        # ── SAVE EXTRACTED SELECTORS ON SUCCESS ────────────────────────────────
        if success:
            try:
                saved_count = await selector_extractor.save_to_database()
                await db_log(job_id, f"Extracted and saved {saved_count} selectors")
            except Exception as e:
                print(f"[Filler] Failed to save selectors: {e}")
        # ───────────────────────────────────────────────────────────────────────

        # ── EXPORT PDF ────────────────────────────────────────────────────────
        pdf_url = await sm.export_pdf()
        # ───────────────────────────────────────────────────────────────────────

        # ── CLEANUP ───────────────────────────────────────────────────────────
        if uses_s3:
            self._cleanup_s3_files(job_id)

        return {
            "university": self.university_name,
            "success": success,
            "summary": result or "No result returned",
            "pdf_url": pdf_url,
            "guardrail_summary": guardrails.get_summary(),
        }
