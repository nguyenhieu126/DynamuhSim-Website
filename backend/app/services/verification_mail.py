"""Brevo SMTP transport. Never log credentials, recipient addresses or OTPs."""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from app.core.config import Settings


class MailUnavailable(Exception):
    pass


def require_mail_configuration(settings: Settings):
    if (settings.email_provider.lower() not in {"brevo", "smtp"} or not settings.smtp_host
            or settings.smtp_port not in {465, 587} or not settings.smtp_username
            or not settings.smtp_password or not settings.smtp_password.get_secret_value()
            or not settings.email_from or not settings.otp_pepper
            or len(settings.otp_pepper.get_secret_value()) < 32):
        raise MailUnavailable("Email configuration is incomplete.")


def send_verification_email(settings: Settings, destination: str, code: str):
    send_email(settings, destination, "PBL6 - Verify your email",
               f"Your PBL6 verification code is: {code}\n\n"
               "This code expires in 5 minutes. Do not share it.\n"
               "If you did not request this account, ignore this email.")


def send_verification_invitation(settings: Settings, destination: str, code: str, link: str):
    send_email(settings, destination, "PBL6 - Verify your new account",
               f"An Administrator created a PBL6 account for you.\n\n"
               f"Open this page and enter the verification code:\n{link}\n\nCode: {code}\n\n"
               "This code expires in 5 minutes. Use Resend Code on that page if it expires.\n"
               "After verification, sign in with the password provided by your Administrator, "
               "or use Forgot Password to choose your own.\n"
               "If you do not recognize this account, ignore this email.")


def send_password_reset_email(settings: Settings, destination: str, link: str):
    send_email(settings, destination, "PBL6 - Reset your password",
               f"Reset your PBL6 password using this link:\n{link}\n\n"
               "This link expires in 15 minutes and can only be used once.\n"
               "If you did not request this, ignore this email. Your password is unchanged.")


def send_email(settings: Settings, destination: str, subject: str, body: str):
    require_mail_configuration(settings)
    message = EmailMessage()
    message["From"] = formataddr((settings.email_from_name, settings.email_from))
    message["To"] = destination
    message["Subject"] = subject
    message.set_content(body)
    try:
        context = ssl.create_default_context()
        factory = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        kwargs = {"context": context} if settings.smtp_port == 465 else {}
        with factory(settings.smtp_host, settings.smtp_port, timeout=8, **kwargs) as smtp:
            if settings.smtp_port == 587:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
            smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            if smtp.send_message(message):
                raise MailUnavailable("Email was not accepted.")
    except (OSError, smtplib.SMTPException, ValueError):
        raise MailUnavailable("Email delivery is unavailable.") from None
