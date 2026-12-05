import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger(__name__)
SMTP_TIMEOUT_SECONDS = 5
PASSWORD_RESET_MINUTES = 15


def send_signup_email(email: str, token: str) -> None:
    _send_verification_email(email, token, "/register/verify", "set your password and finish signup")


def send_google_verification_email(email: str, token: str) -> None:
    _send_verification_email(email, token, "/auth/google", "verify your email for Google sign-in")


def send_password_reset_email(email: str, token: str) -> None:
    _send_link_email(
        email, token, "/reset-password", "reset your password",
        "Reset your Warmline password", PASSWORD_RESET_MINUTES,
    )


def _send_verification_email(email: str, token: str, path: str, action: str) -> None:
    _send_link_email(
        email, token, path, action, "Verify your email for Warmline", get_settings().signup_token_minutes
    )


def _send_link_email(
    email: str, token: str, path: str, action: str, subject: str, minutes: int
) -> None:
    settings = get_settings()
    password = settings.signup_smtp_password.get_secret_value()
    security = settings.signup_smtp_security
    if not settings.signup_smtp_host or (
        security == "plain" and (settings.app_env == "production" or password)
    ):
        logger.error("Owner mail sender is unavailable")
        return

    try:
        link = f"{settings.public_chat_base_url}{path}#{token}"
        message = EmailMessage()
        message["From"] = settings.signup_mail_from
        message["To"] = email
        message["Subject"] = subject
        message.set_content(
            f"Open this link to {action}:\n\n{link}\n\n"
            f"The link expires in {minutes} minutes. "
            "If you didn't request it, you can ignore this email."
        )
        address = (settings.signup_smtp_host, settings.signup_smtp_port)
        if security == "tls":
            smtp = smtplib.SMTP_SSL(
                *address, timeout=SMTP_TIMEOUT_SECONDS, context=ssl.create_default_context()
            )
        else:
            smtp = smtplib.SMTP(*address, timeout=SMTP_TIMEOUT_SECONDS)
        with smtp:
            if security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            if settings.signup_smtp_username:
                smtp.login(settings.signup_smtp_username, password)
            smtp.send_message(message)
    except (OSError, ValueError):
        # Provider replies can echo addresses or message contents.
        logger.warning("Owner email delivery failed")
