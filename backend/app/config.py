"""Central configuration. Everything is local; nothing here is a secret."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")

HOST = os.environ.get("GAD_HOST", "127.0.0.1")
PORT = int(os.environ.get("GAD_PORT", "8000"))

DATA_DIR = Path(os.environ.get("GAD_DATA_DIR", PROJECT_ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_URL = f"sqlite:///{(DATA_DIR / 'gmail_downloader.db').as_posix()}"
TOKEN_FILE = DATA_DIR / "token.json"
LOG_FILE = DATA_DIR / "app.log"
PID_FILE = DATA_DIR / "server.pid"

_cred = Path(os.environ.get("GMAIL_CREDENTIALS_FILE", "credentials.json"))
CREDENTIALS_FILE = _cred if _cred.is_absolute() else BACKEND_DIR / _cred

FRONTEND_DIR = PROJECT_ROOT / "frontend"
DEFAULT_DOWNLOAD_DIR = PROJECT_ROOT / "downloads"

# Read-only scope: the app can never send, delete or modify mail.
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
