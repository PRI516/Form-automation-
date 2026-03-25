"""
Screenshot Utility
------------------
Captures browser page screenshots during agent execution
and uploads them to S3 for storage alongside job logs.

Screenshots are taken:
  - On each agent step (configurable interval)
  - On final submission page
  - On any error/failure

S3 path pattern:
  screenshots/{job_id}/{step}_{timestamp}.png
"""

import asyncio
import boto3
import io
from datetime import datetime
from pathlib import Path
from typing import Optional

from config import S3_BUCKET_NAME, S3_REGION, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY


class ScreenshotManager:
    """Captures and uploads screenshots to S3 during browser automation."""

    def __init__(self, job_id: str, university: str):
        self.job_id = job_id
        self.university = university
        self.screenshots: list[dict] = []  # [{step, label, s3_url, timestamp}]
        self._step_counter = 0
        self._client = None

    def _get_client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3",
                region_name=S3_REGION,
                aws_access_key_id=S3_ACCESS_KEY_ID or None,
                aws_secret_access_key=S3_SECRET_ACCESS_KEY or None,
            )
        return self._client

    def _s3_key(self, label: str) -> str:
        ts = datetime.utcnow().strftime("%H%M%S")
        safe_label = label.replace(" ", "_").lower()
        return f"screenshots/{self.job_id}/{self._step_counter:03d}_{safe_label}_{ts}.png"

    def _upload(self, file_bytes: bytes, s3_key: str, content_type: str = "image/png") -> Optional[str]:
        """Upload file bytes to S3. Returns public URL or None on failure."""
        try:
            try:
                self._get_client().put_object(
                    Bucket=S3_BUCKET_NAME,
                    Key=s3_key,
                    Body=file_bytes,
                    ContentType=content_type,
                    ACL="public-read",
                )
            except Exception as e_acl:
                 # If bucket blocks public ACLs, try private upload
                 print(f"[Screenshot]  Public upload failed ({e_acl}), retrying private upload...")
                 self._get_client().put_object(
                    Bucket=S3_BUCKET_NAME,
                    Key=s3_key,
                    Body=file_bytes,
                    ContentType=content_type,
                 )

            url = f"https://{S3_BUCKET_NAME}.s3.{S3_REGION}.amazonaws.com/{s3_key}"
            return url
        except Exception as e:
            print(f"[Screenshot]  Failed to upload {s3_key}: {e}")
            return None

    async def capture(self, page, label: str = "step") -> Optional[str]:
        """
        Capture a screenshot from a Playwright page object and upload to S3.

        Args:
            page: Playwright page object (browser.get_current_page() or similar)
            label: Human-readable label for this screenshot (e.g. 'section_1', 'submission', 'error')

        Returns:
            S3 URL of the uploaded screenshot, or None on failure
        """
        self._step_counter += 1
        timestamp = datetime.utcnow().isoformat()

        try:
            # Capture full page screenshot as bytes
            try:
                image_bytes = await page.screenshot(full_page=True)
            except TypeError as te:
                if "unexpected keyword argument" in str(te):
                     print(f"[Screenshot]  'full_page' not supported, capturing viewport only.")
                     image_bytes = await page.screenshot()
                else:
                    raise te
        except Exception as e:
            print(f"[Screenshot]  Failed to capture screenshot '{label}': {e}")
            return None

        import base64
        if isinstance(image_bytes, str):
            if image_bytes.startswith('data:image'):
                image_bytes = image_bytes.split(',')[1]
            image_bytes = base64.b64decode(image_bytes)

        s3_key = self._s3_key(label)

        if image_bytes:
            entry = {
                "step": self._step_counter,
                "label": label,
                "image_bytes": image_bytes,
                "timestamp": timestamp,
            }
            self.screenshots.append(entry)
            print(f"[Screenshot]  Captured '{label}' to memory buffer")

        return None

    async def capture_from_browser(self, browser, label: str = "step") -> Optional[str]:
        """
        Capture screenshot from a browser-use BrowserSession object.
        Uses browser.take_screenshot() which works in browser-use 0.11.x
        """
        try:
            #  browser-use 0.11.x BrowserSession has take_screenshot() directly
            if hasattr(browser, "take_screenshot"):
                image_bytes = await browser.take_screenshot()
                if image_bytes:
                    import base64
                    if isinstance(image_bytes, str):
                        # Playwright take_screenshot might return pure base64 without prefix
                        if image_bytes.startswith('data:image'):
                            image_bytes = image_bytes.split(',')[1]
                        # Decode the raw base64 string
                        image_bytes = base64.b64decode(image_bytes)

                    self._step_counter += 1
                    timestamp = datetime.utcnow().isoformat()
                    
                    entry = {
                        "step": self._step_counter,
                        "label": label,
                        "image_bytes": image_bytes,
                        "timestamp": timestamp,
                    }
                    self.screenshots.append(entry)
                    print(f"[Screenshot]  Captured '{label}' to memory buffer")
                    return None


            print(f"[Screenshot]  Browser does not support take_screenshot(). Attributes: {[a for a in dir(browser) if not a.startswith('_')]}")
            return None

        except Exception as e:
            print(f"[Screenshot]  Error capturing screenshot '{label}': {e}")
            return None

    async def export_pdf(self) -> Optional[str]:
        """
        Merge all buffered screenshots into a single PDF document and upload to S3.
        Returns the S3 URL of the generated PDF.
        """
        if not self.screenshots:
            print("[Screenshot]  No screenshots to export to PDF.")
            return None

        try:
            from PIL import Image
            import io

            # Convert all byte buffers to PIL Images
            images = []
            for entry in self.screenshots:
                img_bytes = entry.get("image_bytes")
                if img_bytes:
                    try:
                        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                        images.append(img)
                    except Exception as e:
                        print(f"[Screenshot]  Failed to parse image for step {entry['step']}: {e}")

            if not images:
                return None

            print(f"[Screenshot]  Generating PDF from {len(images)} captured frames...")

            # Save as PDF to a byte stream
            pdf_bytes_io = io.BytesIO()
            if len(images) == 1:
                images[0].save(pdf_bytes_io, format="PDF", resolution=100.0)
            else:
                images[0].save(
                    pdf_bytes_io, 
                    format="PDF", 
                    resolution=100.0, 
                    save_all=True, 
                    append_images=images[1:]
                )
            
            pdf_bytes = pdf_bytes_io.getvalue()

            # Upload PDF to S3
            timestamp = datetime.utcnow().strftime("%H%M%S")
            s3_key = f"screenshots/{self.job_id}/run_report_{timestamp}.pdf"

            loop = asyncio.get_event_loop()
            url = await loop.run_in_executor(None, self._upload, pdf_bytes, s3_key, "application/pdf")

            if url:
                print(f"[Screenshot]  Successfully published PDF report â†’ {url}")
                
                 # â”€â”€ Persist single PDF to MySQL â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
                try:
                    from core.database import save_screenshot
                    await save_screenshot(
                        job_id=self.job_id,
                        step=999,  # Arbitrary step for the grand rollup
                        label="pdf_report",
                        s3_url=url,
                    )
                except Exception as db_err:
                    print(f"[Screenshot]  Failed to save PDF url to DB: {db_err}")

                return url

        except Exception as e:
            print(f"[Screenshot]  Error generating PDF: {e}")
            import traceback
            traceback.print_exc()

        return None

    def get_all(self) -> list[dict]:
        """Return all captured screenshots metadata."""
        clean_screenshots = []
        for s in self.screenshots:
            entry = s.copy()
            entry.pop("image_bytes", None)
            clean_screenshots.append(entry)
        return clean_screenshots

    def summary(self) -> dict:
        """Return a summary dict for inclusion in job logs."""
        return {
            "total_screenshots": len(self.screenshots),
            "screenshots": self.screenshots,
        }
