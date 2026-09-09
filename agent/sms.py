"""Twilio SMS send for the provider-approval flow.

Pure stdlib (urllib) so it imports cleanly across both venvs, same as store.py and gcal.py. Only
sending lives here — the inbound side (a provider's "YES 4821" reply) arrives as a webhook POST
straight to the FastAPI server, since that's a plain HTTP callback with no LiveKit call involved.
"""

from __future__ import annotations

import base64
import os
import urllib.error
import urllib.parse
import urllib.request

API_URL_TEMPLATE = "https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"


class SmsSendError(Exception):
    pass


def send_sms(to_number: str, body: str) -> None:
    # Every failure mode below — missing config or the actual API call — normalizes to
    # SmsSendError, so every caller (the agent's tool code, the server's inbound webhook) only
    # ever needs to handle one exception type to keep a texting failure from becoming a hard error.
    try:
        account_sid = os.environ["TWILIO_ACCOUNT_SID"]
        auth_token = os.environ["TWILIO_AUTH_TOKEN"]
        from_number = os.environ["TWILIO_FROM_NUMBER"]
    except KeyError as e:
        raise SmsSendError(f"Twilio isn't configured (missing {e}); can't text {to_number}") from e

    url = API_URL_TEMPLATE.format(account_sid=account_sid)
    data = urllib.parse.urlencode({"To": to_number, "From": from_number, "Body": body}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    token = base64.b64encode(f"{account_sid}:{auth_token}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        raise SmsSendError(f"Twilio send to {to_number} failed: HTTP {e.code} {e.read()[:300]}") from e
    except urllib.error.URLError as e:
        raise SmsSendError(f"Twilio send to {to_number} failed: {e}") from e
