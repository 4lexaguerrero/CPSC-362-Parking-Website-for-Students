"""Send password reset emails.

If SMTP settings are present in environment variables, a real email is sent.
Otherwise (the default for local development) the reset link is printed in
the terminal running the server, so the flow can be demoed without an email
account. Credentials are only ever read from the environment, never stored in
the code or the repository.

Environment variables for real email:
    SMTP_HOST       e.g. smtp.gmail.com
    SMTP_PORT       default 587 (STARTTLS)
    SMTP_USERNAME   the account to send from
    SMTP_PASSWORD   an app password for that account
    SMTP_FROM       optional "From" address, defaults to SMTP_USERNAME
"""
import logging
import os
import smtplib
from email.message import EmailMessage


logger = logging.getLogger(__name__)


def smtp_configured():
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_USERNAME"))


def build_reset_email(to_address, first_name, reset_link, minutes_valid):
    message = EmailMessage()
    message["Subject"] = "Reset your Spotter password"
    message["From"] = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USERNAME", "")
    message["To"] = to_address
    message.set_content(
        f"Hi {first_name},\n\n"
        "Someone asked to reset the password for your Spotter account. "
        "If that was you, open this link to choose a new password:\n\n"
        f"{reset_link}\n\n"
        f"The link works once and expires in {minutes_valid} minutes.\n\n"
        "If you didn't ask for this, you can ignore this email. "
        "Your password won't change.\n\n"
        "- Titan Spot Watch"
    )
    return message


def send_reset_email(to_address, first_name, reset_link, minutes_valid):
    """Send the reset link. Returns True if it was handed off successfully."""
    if not smtp_configured():
        # Development mode: show the link to whoever runs the server.
        print(
            "\n=== Password reset link (email is not set up, so it is shown here) ===\n"
            f"For: {to_address}\n{reset_link}\n"
            "=====================================================================\n",
            flush=True,
        )
        return True

    message = build_reset_email(to_address, first_name, reset_link, minutes_valid)
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
        with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(os.environ["SMTP_USERNAME"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException, ValueError) as error:
        # Never show mail errors to the visitor; just record them for the admin.
        logger.error("Could not send password reset email: %s", error)
        return False
