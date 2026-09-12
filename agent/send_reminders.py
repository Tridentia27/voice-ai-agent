"""Standalone appointment-reminder poller.

Runs as its own long-lived process (see start.sh) rather than inside the LiveKit worker or the
FastAPI server — it has nothing to do with either one, just needs the same SQLite file, which it
gets for free by sharing this container's persistent disk (DATA_DIR).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

import email_notify
import sms
import store

logger = logging.getLogger("send_reminders")
logging.basicConfig(level=logging.INFO)

POLL_INTERVAL_SECONDS = 15 * 60
REMINDER_WINDOW_HOURS = 24


def _fmt_dt(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%a %b %-d at %-I:%M %p")


def send_due_reminders() -> None:
    due = store.list_appointments_needing_reminder(REMINDER_WINDOW_HOURS)
    for appt in due:
        when = _fmt_dt(appt["start_at"])
        message = (
            f"Reminder: your {appt['appt_type_name']} appointment with {appt['provider_name']} "
            f"is tomorrow, {when}. Reply to this practice if you need to reschedule."
        )
        if appt.get("mobile_phone"):
            try:
                sms.send_sms(appt["mobile_phone"], message)
            except sms.SmsSendError as e:
                logger.warning("reminder SMS failed for appointment #%s: %s", appt["id"], e)
        if appt.get("email"):
            try:
                email_notify.send_email(appt["email"], "Appointment reminder — SquawkVoice Dental", message)
            except email_notify.EmailSendError as e:
                logger.warning("reminder email failed for appointment #%s: %s", appt["id"], e)
        # Marked reminded regardless of send success — a persistently failing number/address
        # would otherwise retry forever every poll; the booking confirmation already went out
        # from the same channels, so this is a secondary nicety, not the only notice they get.
        store.mark_reminded(appt["id"])
        logger.info("reminded appointment #%s (%s %s)", appt["id"], appt["first_name"], appt["last_name"])


def main() -> None:
    store.init_db()
    logger.info("Reminder poller started — checking every %s minutes", POLL_INTERVAL_SECONDS // 60)
    while True:
        try:
            send_due_reminders()
        except Exception:
            logger.exception("reminder poll failed")
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
