"""Google Calendar OAuth + event creation for provider calendars.

Pure stdlib (urllib) so it imports cleanly across both venvs, same as store.py. This is a
per-provider OAuth flow: each dentist connects their own calendar once (via the console), we store
their refresh token, and the agent uses it to create an event on their calendar when it books an
appointment for them. This is a separate OAuth app/credentials from any claude.ai connector — the
deployed agent has no access to that.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
SCOPE = "https://www.googleapis.com/auth/calendar.events"


def _client_id() -> str:
    return os.environ["GOOGLE_OAUTH_CLIENT_ID"]


def _client_secret() -> str:
    return os.environ["GOOGLE_OAUTH_CLIENT_SECRET"]


def _post_form(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    # Explicit timeout — this runs inside asyncio.to_thread from a live call (see
    # dental_agent.py's _add_to_provider_calendar), so an unbounded default socket timeout would
    # mean a stalled Google endpoint could tie up that thread far longer than the caller expects.
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())


def get_authorization_url(provider_id: int, redirect_uri: str) -> str:
    """Build the URL to send a provider to for calendar consent. `state` carries the provider id
    so the callback knows whose token this is."""
    params = {
        "client_id": _client_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # ensures a refresh_token is returned even on repeat consent
        "state": str(provider_id),
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    """Exchange an OAuth code for tokens. Returns dict with 'refresh_token', 'access_token', etc."""
    return _post_form(
        TOKEN_URL,
        {
            "client_id": _client_id(),
            "client_secret": _client_secret(),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
    )


def _get_access_token(refresh_token: str) -> str:
    result = _post_form(
        TOKEN_URL,
        {
            "client_id": _client_id(),
            "client_secret": _client_secret(),
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    return result["access_token"]


def create_event(
    refresh_token: str,
    summary: str,
    description: str,
    location: str,
    start_iso: str,
    end_iso: str,
    time_zone: str = "America/Los_Angeles",
) -> dict:
    """Create an event on the provider's primary calendar. Raises on failure — callers should
    catch and treat as non-fatal (the booking itself already succeeded in the mock PMS)."""
    access_token = _get_access_token(refresh_token)
    body = json.dumps(
        {
            "summary": summary,
            "description": description,
            "location": location,
            "start": {"dateTime": start_iso, "timeZone": time_zone},
            "end": {"dateTime": end_iso, "timeZone": time_zone},
        }
    ).encode()
    req = urllib.request.Request(EVENTS_URL, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {access_token}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())
