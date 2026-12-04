"""Tell the team when a job finishes or fails: Slack webhook and/or email. Both optional; never crashes the worker."""

import smtplib
from email.message import EmailMessage

import requests

from backend.config import setting


def notify(subject: str, body: str) -> None:
    url = setting("SLACK_WEBHOOK_URL")
    if url:
        try:
            requests.post(url, json={"text": f"*{subject}*\n{body}"}, timeout=15).raise_for_status()
        except Exception as e:
            print(f"Slack notification failed: {e}", flush=True)

    host, to = setting("SMTP_HOST"), setting("NOTIFY_EMAIL")
    if host and to:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, setting("SMTP_FROM", setting("SMTP_USER")), to
        msg.set_content(body)
        try:
            with smtplib.SMTP(host, int(setting("SMTP_PORT", "587")), timeout=30) as s:
                s.starttls()
                if setting("SMTP_USER"):
                    s.login(setting("SMTP_USER"), setting("SMTP_PASSWORD"))
                s.send_message(msg)
        except Exception as e:
            print(f"Email notification failed: {e}", flush=True)
