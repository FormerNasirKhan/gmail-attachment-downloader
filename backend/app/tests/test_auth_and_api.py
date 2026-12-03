import json

import pytest
from fastapi.testclient import TestClient

from app import state
from app.errors import AuthError, ConfigError
from app.services.oauth_service import OAuthService


def test_missing_credentials_file_gives_setup_hint(tmp_path):
    svc = OAuthService(tmp_path / "nope.json", tmp_path / "token.json")
    with pytest.raises(ConfigError, match="README"):
        svc.start_login("http://127.0.0.1:8000/api/auth/callback")


def test_not_connected_and_invalid_state_and_corrupt_token(tmp_path):
    svc = OAuthService(tmp_path / "c.json", tmp_path / "token.json")
    with pytest.raises(AuthError):
        svc.load_credentials()
    with pytest.raises(AuthError, match="expired or is invalid"):
        svc.finish_login("bogus-state", "code")
    (tmp_path / "token.json").write_text("not json")
    with pytest.raises(AuthError, match="reconnect"):
        svc.load_credentials()
    assert not (tmp_path / "token.json").exists()          # bad token removed


def test_revoked_refresh_token_is_handled_and_token_deleted(tmp_path, monkeypatch):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials
    tok = tmp_path / "token.json"
    tok.write_text(json.dumps({"token": "x", "refresh_token": "r", "client_id": "i", "client_secret": "s",
                               "token_uri": "https://oauth2.googleapis.com/token",
                               "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                               "expiry": "2000-01-01T00:00:00Z"}))
    monkeypatch.setattr(Credentials, "refresh", lambda self, req: (_ for _ in ()).throw(RefreshError("revoked")))
    svc = OAuthService(tmp_path / "c.json", tok)
    with pytest.raises(AuthError, match="revoked"):
        svc.load_credentials()
    assert not tok.exists()


def test_only_readonly_scope_is_requested():
    from app import config
    assert config.SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]


@pytest.fixture
def client():
    from app.main import APP_TOKEN, app
    c = TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    c.headers["x-app-token"] = APP_TOKEN
    return c


def test_api_requires_token_and_loopback_host(client):
    from app.main import app
    assert TestClient(app, base_url="http://127.0.0.1:8000").get("/api/settings").status_code == 403
    assert TestClient(app, base_url="http://evil.example").get("/api/settings",
                                                            headers=client.headers).status_code == 403
    assert client.get("/api/settings").status_code == 200
    assert client.post("/api/settings", headers={"origin": "http://evil.example"}).status_code in (403, 405)
    assert client.put("/api/settings", json={}, headers={"origin": "http://evil.example"}).status_code == 403


def test_index_embeds_token_and_sets_csp(client):
    r = TestClient(client.app, base_url="http://127.0.0.1:8000").get("/")
    assert r.status_code == 200 and "__APP_TOKEN__" not in r.text and "default-src 'self'" in r.headers["content-security-policy"]


def test_settings_roundtrip_and_validation(client):
    r = client.put("/api/settings", json={"extensions": ["PDF", ".xlsx"], "max_concurrent": 5})
    assert r.json()["extensions"] == ["pdf", "xlsx"] and client.get("/api/settings").json()["max_concurrent"] == 5
    assert client.put("/api/settings", json={"max_concurrent": 99}).status_code == 422


def test_api_error_shapes_are_friendly(client):
    r = client.post("/api/scans", json={"text": "x", "field": "all"})        # not connected
    assert r.status_code == 401 and "connect" in r.json()["detail"].lower()
    r = client.post("/api/downloads/pause")
    assert r.status_code == 400 and "No download" in r.json()["detail"]
    assert client.post("/api/folder/validate", json={"path": "relative"}).status_code == 400


def test_full_flow_through_api_with_mocked_gmail(client, tmp_path, monkeypatch):
    from app.tests.fakes import PDF, FakeGmail, make_message
    fake = FakeGmail([make_message("1", sender="Al <al@x.com>", files=[("a.pdf", PDF, "application/pdf")])])
    monkeypatch.setattr(state, "gmail", fake)
    monkeypatch.setattr(state.scans, "_gmail_provider", lambda: fake)
    monkeypatch.setattr(state.downloads, "_gmail_provider", lambda: fake)
    sid = client.post("/api/scans", json={"text": "", "field": "all"}).json()["scan_id"]
    state.scans.wait()
    assert client.get(f"/api/scans/{sid}/summary").json()["by_extension"] == {"pdf": 1}
    prev = client.post(f"/api/scans/{sid}/preview", json={"extensions": ["pdf"]}).json()
    assert prev["attachments"] == 1
    r = client.post("/api/downloads/start", json={"scan_id": sid, "extensions": ["pdf"], "download_dir": str(tmp_path / "dl")})
    assert r.status_code == 200, r.text
    state.downloads.wait_idle()
    assert (tmp_path / "dl" / "al@x.com" / "a.pdf").exists()
    h = client.get("/api/history").json()
    assert h["total"] == 1 and h["items"][0]["status"] == "Successfully Downloaded"
    csv = client.get("/api/history/export.csv")
    assert csv.headers["content-type"].startswith("text/csv") and "a.pdf" in csv.text
    d = client.get("/api/dashboard").json()
    assert d["downloaded"] == 1 and d["failed"] == 0
