"""
S3 Document Downloader
----------------------
Downloads application documents from AWS S3 to a local temp directory
so the browser-use agent can upload them via file inputs.

Usage:
    downloader = S3Downloader()
    local_paths = await downloader.download_all(document_upload_data, job_id)
    # ... run agent with local_paths ...
    downloader.cleanup(job_id)
"""

import os
import asyncio
import shutil
from pathlib import Path
from typing import Optional

import boto3
from botocore.exceptions import ClientError, NoCredentialsError

from config import (
    S3_BUCKET_NAME,
    S3_ASSETS_BUCKET_NAME,
    S3_REGION,
    S3_ACCESS_KEY_ID,
    S3_SECRET_ACCESS_KEY,
    TEMP_DOWNLOAD_DIR,
)


class S3Downloader:
    """Downloads files from S3 to local temp storage for browser uploads."""

    def __init__(self):
        self._client = None

    def _get_client(self):
        """Lazy-init boto3 S3 client."""
        if self._client is None:
            self._client = boto3.client(
                "s3",
                region_name=S3_REGION,
                aws_access_key_id=S3_ACCESS_KEY_ID or None,
                aws_secret_access_key=S3_SECRET_ACCESS_KEY or None,
            )
        return self._client

    def _job_dir(self, job_id: str) -> Path:
        """Returns the temp directory for a specific job."""
        return TEMP_DOWNLOAD_DIR / job_id

    def _download_one(self, s3_key: str, local_path: Path) -> Optional[str]:
        """
        Download a single file from S3.
        Returns local path string on success, None on failure.
        """
        from urllib.parse import unquote
        # Normalize: decode any percent-encoded characters (e.g. %20 â†’ space)
        s3_key = unquote(s3_key)
        try:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            print(f"[S3] Downloading s3://{S3_ASSETS_BUCKET_NAME}/{s3_key} â†’ {local_path}")
            self._get_client().download_file(S3_ASSETS_BUCKET_NAME, s3_key, str(local_path))
            print(f"[S3]  Downloaded: {local_path.name}")
            return str(local_path)
        except ClientError as e:
            print(f"[S3]  ClientError downloading '{s3_key}': {e}")
            return None
        except NoCredentialsError:
            print("[S3]  No AWS credentials found. Check S3_BUCKET_NAME, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY in .env")
            return None
        except Exception as e:
            print(f"[S3]  Unexpected error downloading '{s3_key}': {e}")
            return None

    async def download_all(self, document_upload: dict, job_id: str) -> list[str]:
        """
        Download all files from the documentUpload payload section.

        Expected payload format:
            {
                "files": {
                    "passport": "system/upload/.../Passport.pdf",
                    "cv": "system/upload/.../CV.pdf",
                    "englishCertificate": "...",
                    "miscellaneous": "...",
                    "academic": "..."
                }
            }

        Returns:
            List of local file paths that were successfully downloaded.
        """
        files: dict = document_upload.get("files", {})
        if not files:
            print("[S3] No files found in documentUpload.files")
            return []

        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)

        local_paths = []

        # Run downloads in a thread pool (boto3 is sync)
        loop = asyncio.get_event_loop()
        tasks = []

        for doc_type, s3_key in files.items():
            if not s3_key:
                print(f"[S3] Skipping '{doc_type}' â€” empty path")
                continue

            # Preserve original filename from the S3 key
            filename = Path(s3_key).name
            local_path = job_dir / filename

            task = loop.run_in_executor(
                None, self._download_one, s3_key, local_path
            )
            tasks.append((doc_type, task))

        for doc_type, task in tasks:
            result = await task
            if result:
                local_paths.append(result)
            else:
                print(f"[S3]  Failed to download '{doc_type}' â€” it will be skipped")

        print(f"[S3] Downloaded {len(local_paths)}/{len(tasks)} files to {job_dir}")
        return local_paths

    def cleanup(self, job_id: str):
        """Delete the temp directory for this job after the agent finishes."""
        job_dir = self._job_dir(job_id)
        if job_dir.exists():
            shutil.rmtree(job_dir)
            print(f"[S3]  Cleaned up temp files for job {job_id}")


# Global singleton
s3_downloader = S3Downloader()
