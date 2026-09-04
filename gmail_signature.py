"""Gmail OAuth + signature read/write helpers.

Auth model:
  - One OAuth refresh token per Google account, stored in macOS Keychain.
  - The token authorizes us to read/write the signature for any sendAs alias
    owned by that account.
  - Scope is gmail.settings.basic (the minimum to update signatures).

Tokens are keyed by the *authenticating* account email (the Google account you
sign in to during the OAuth flow), not by the sendAs alias.
"""

from __future__ import annotations

import json
import os

import keyring
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.settings.basic"]
KEYRING_SERVICE = "location-inserter-gmail"
DEFAULT_CLIENT_SECRET = "client_secret.json"


def _client_secret_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), DEFAULT_CLIENT_SECRET)


def _load_creds(auth_email: str) -> Credentials | None:
    raw = keyring.get_password(KEYRING_SERVICE, auth_email)
    if not raw:
        return None
    info = json.loads(raw)
    return Credentials.from_authorized_user_info(info, SCOPES)


def _save_creds(auth_email: str, creds: Credentials) -> None:
    keyring.set_password(KEYRING_SERVICE, auth_email, creds.to_json())


def _run_oauth_flow() -> Credentials:
    secret = _client_secret_path()
    if not os.path.exists(secret):
        raise RuntimeError(
            f"Missing OAuth client secret at {secret}. "
            "Create one in Google Cloud Console (Desktop app) and save it as client_secret.json."
        )
    flow = InstalledAppFlow.from_client_secrets_file(secret, SCOPES)
    return flow.run_local_server(port=0)


def get_credentials(auth_email: str | None = None) -> tuple[str, Credentials]:
    """Return (auth_email, creds) for an authorized account.

    If auth_email is given, loads (and refreshes) the token for that account, or
    raises if it isn't authorized. If None, runs the interactive OAuth flow and
    learns the email from the resulting profile.
    """
    if auth_email:
        creds = _load_creds(auth_email)
        if creds and creds.valid:
            return auth_email, creds
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _save_creds(auth_email, creds)
            return auth_email, creds
        raise RuntimeError(
            f"No valid credentials for {auth_email}. Run bootstrap_signature.py first."
        )

    creds = _run_oauth_flow()
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = service.users().getProfile(userId="me").execute()
    email = profile["emailAddress"]
    _save_creds(email, creds)
    return email, creds


def list_send_as(creds: Credentials) -> list[dict]:
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return service.users().settings().sendAs().list(userId="me").execute().get("sendAs", [])


def get_signature(creds: Credentials, send_as_email: str) -> str:
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    entry = (
        service.users().settings().sendAs().get(userId="me", sendAsEmail=send_as_email).execute()
    )
    return entry.get("signature", "")


def set_signature(creds: Credentials, send_as_email: str, html: str) -> None:
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    service.users().settings().sendAs().patch(
        userId="me",
        sendAsEmail=send_as_email,
        body={"signature": html},
    ).execute()
