"""Process-wide singletons."""
from app.services.download_manager import DownloadManager
from app.services.email_scanner import ScanManager
from app.services.gmail_service import GmailService
from app.services.oauth_service import OAuthService

oauth = OAuthService()
gmail = GmailService(oauth.load_credentials)


def connected_gmail():
    """Gmail client, but only if valid credentials exist (raises AuthError otherwise)."""
    oauth.load_credentials()
    return gmail


scans = ScanManager(lambda: connected_gmail())
downloads = DownloadManager(lambda: connected_gmail())
