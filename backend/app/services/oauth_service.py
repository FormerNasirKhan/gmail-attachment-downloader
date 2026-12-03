"""Google OAuth 2.0 (loopback redirect). Passwords are never seen; tokens never logged."""
from __future__ import annotations

import logging
import os
import threading
import time

import requests
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from app import config
from app.errors import AuthError, ConfigError

logger = logging.getLogger("gad")


class OAuthService:
    def __init__(self, credentials_file=None, token_file=None):
        self._cred_file = credentials_file
        self._token_file = token_file
        self._flows: dict[str, tuple[Flow, float]] = {}
        self._creds: Credentials | None = None
        self._lock = threading.RLock()

    @property
    def credentials_file(self):
        return self._cred_file or config.CREDENTIALS_FILE

    @property
    def token_file(self):
        return self._token_file or config.TOKEN_FILE

    def has_client_secrets(self) -> bool:
        return self.credentials_file.exists()

    def has_token(self) -> bool:
        return self.token_file.exists()

    def start_login(self, redirect_uri: str) -> str:
        if not self.has_client_secrets():
            raise ConfigError(f"Google OAuth credentials file not found at {self.credentials_file}. "
                              "Follow the 'Google Cloud setup' section of the README.")
        try:
            flow = Flow.from_client_secrets_file(str(self.credentials_file), scopes=config.SCOPES,
                                                 redirect_uri=redirect_uri)
        except Exception:
            raise ConfigError("The credentials file is not a valid OAuth client JSON. "
                              "Download a 'Desktop app' client again from Google Cloud Console.")
        url, state = flow.authorization_url(access_type="offline", prompt="consent")
        with self._lock:
            now = time.time()
            self._flows = {k: v for k, v in self._flows.items() if now - v[1] < 600}
            self._flows[state] = (flow, now)
        return url

    def finish_login(self, state: str, code: str) -> Credentials:
        with self._lock:
            entry = self._flows.pop(state, None)
        if not entry:
            raise AuthError("This login attempt expired or is invalid. Please click Connect Gmail again.")
        flow = entry[0]
        old = {k: os.environ.get(k) for k in ("OAUTHLIB_INSECURE_TRANSPORT", "OAUTHLIB_RELAX_TOKEN_SCOPE")}
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # loopback http redirect only
        os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
        try:
            flow.fetch_token(code=code)
        except Exception as e:
            logger.warning("Token exchange failed: %s", type(e).__name__)
            raise AuthError("Google did not accept the authorization. Please try connecting again.")
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        creds = flow.credentials
        if not set(config.SCOPES) <= set(creds.scopes or config.SCOPES):
            raise AuthError("Gmail read permission was not granted. The app needs it to find attachments.")
        self._save(creds)
        return creds

    def _save(self, creds: Credentials):
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(creds.to_json(), encoding="utf-8")
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass
        self._creds = creds

    def _forget(self):
        self._creds = None
        try:
            self.token_file.unlink()
        except FileNotFoundError:
            pass

    def load_credentials(self) -> Credentials:
        """Valid credentials, refreshing automatically. Raises AuthError if reconnecting is needed."""
        with self._lock:
            if self._creds is not None and self._creds.valid:
                return self._creds
            if not self.has_token():
                raise AuthError("Gmail is not connected. Please connect your account.")
            try:
                creds = self._creds or Credentials.from_authorized_user_file(str(self.token_file), config.SCOPES)
            except Exception:
                self._forget()
                raise AuthError("The stored Gmail token is invalid. Please reconnect your account.")
            if not creds.valid:
                if not creds.refresh_token:
                    self._forget()
                    raise AuthError("Gmail access expired. Please reconnect your account.")
                try:
                    creds.refresh(Request())
                except RefreshError:
                    self._forget()
                    raise AuthError("Gmail access was revoked or expired. Please reconnect your account.")
                except TransportError:
                    raise AuthError("Could not reach Google to refresh access. Check your internet connection.")
                self._save(creds)
            self._creds = creds
            return creds

    def disconnect(self):
        token = None
        try:
            c = self._creds or Credentials.from_authorized_user_file(str(self.token_file), config.SCOPES)
            token = c.refresh_token or c.token
        except Exception:
            pass
        if token:
            try:
                requests.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=10)
            except requests.RequestException:
                logger.info("Could not reach Google to revoke the token; it was still deleted locally.")
        self._forget()
