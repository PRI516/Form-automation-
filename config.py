import os
from pathlib import Path
import socket
from dotenv import load_dotenv

load_dotenv()

MACHINE_ID = os.getenv("MACHINE_ID", socket.gethostname())

# Server
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
DEBUG = os.getenv("DEBUG", "false").lower() == "true"

# Browser pool
MAX_CONCURRENT_BROWSERS = int(os.getenv("MAX_CONCURRENT_BROWSERS", "5"))

# Browser settings  ← ADD THIS LINE
HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"

# LLM
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")

# GEMINI_MODEL   = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")

# Document storage
DOCUMENTS_DIR = Path(os.getenv("DOCUMENTS_DIR", "/app/documents"))

# AWS S3
S3_ACCESS_KEY_ID = os.getenv("S3_ACCESS_KEY_ID", "")
S3_ACCESS_KEY_ID = os.getenv("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = os.getenv("S3_SECRET_ACCESS_KEY", "")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "crizac-screenshots")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "crizac-screenshots")
S3_ASSETS_BUCKET_NAME = os.getenv("S3_ASSETS_BUCKET_NAME", "crizac-assets")
S3_REGION = os.getenv("S3_REGION", "ap-south-1")
TEMP_DOWNLOAD_DIR = Path(os.getenv("TEMP_DOWNLOAD_DIR", "/tmp/applystack_docs"))
S3_REGION = os.getenv("S3_REGION", "ap-south-1")
TEMP_DOWNLOAD_DIR = Path(
    os.getenv("TEMP_DOWNLOAD_DIR", "/tmp/applystack_docs"))

# MySQL
MYSQL_HOST = os.getenv("MYSQL_HOST", "13.127.69.85")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_HOST = os.getenv("MYSQL_HOST", "13.127.69.85")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB", "applystack")
MYSQL_DB = os.getenv("MYSQL_DB", "applystack")

# Supported universities
SUPPORTED_UNIVERSITIES = [
    "greenwich",
    "ntu",
    "londonmet",
    "hulllondon",
    "wtsd",
    "dublin",
    "wtsdint",
    "ljmu",
    "university_2",
    "university_3",
    "university_4",
]

