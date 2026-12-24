"""Brevo SMTP transport. Never log credentials, recipient addresses or OTPs."""
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr
from threading import Lock

from app.core.config import Settings


class MailUnavailable(Exception):
    pass


class MailDeliveryError(MailUnavailable):
    """Safe delivery classification, without provider responses or addresses."""

    def __init__(self, status: str):
        self.status = status
        super().__init__("Email delivery is unavailable.")


class SmtpChannel:
    """One signed-in SMTP connection, reused by consecutive messages.

    Connecting, TLS and sign-in take about nine round trips (~1.5-2 s to Brevo); a message on an
    open connection takes four. Use only while holding ``lock``.
    """
    KEEP_S = 45.
    TRUST_S = 3.

    def __init__(self):
        self.lock = Lock()
        self.smtp = self.key = None
        self.used_at = 0.

    def open(self, settings: Settings):
        key = (settings.smtp_host, settings.smtp_port, settings.smtp_username,
               settings.smtp_password.get_secret_value())
        if self.smtp is not None and not (key == self.key and self.alive()):
            self.close()
        if self.smtp is None:
            self.smtp, self.key = connect(settings), key
        return self.smtp

    def alive(self):
        idle = time.monotonic() - self.used_at
        if idle >= self.KEEP_S:
            return False
        if idle < self.TRUST_S:
            return True
        try:
            # Checked before a message starts, so a dropped connection never leaves delivery unclear.
            return self.smtp.noop()[0] == 250
        except (OSError, smtplib.SMTPException):
            return False

    def close(self):
        smtp, self.smtp = self.smtp, None
        if smtp is not None:
            try:
                smtp.close()
            except (OSError, smtplib.SMTPException):
                pass


# Sign-in codes never wait behind a batch of robot notifications.
ACCOUNT_CHANNEL, NOTIFICATION_CHANNEL = SmtpChannel(), SmtpChannel()


def connect(settings: Settings):
    context = ssl.create_default_context()
    factory = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
    kwargs = {"context": context} if settings.smtp_port == 465 else {}
    client = factory(settings.smtp_host, settings.smtp_port, timeout=8, **kwargs)
    try:
        smtp = client.__enter__()
        if settings.smtp_port == 587:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        return smtp
    except BaseException:
        client.close()
        raise


def warm_notification_channel(settings: Settings):
    """Sign in to SMTP while the queue is still being read; failures surface on the real send."""
    try:
        require_transport_configuration(settings)
        with NOTIFICATION_CHANNEL.lock:
            NOTIFICATION_CHANNEL.open(settings)
            NOTIFICATION_CHANNEL.used_at = time.monotonic()
    except (MailUnavailable, OSError, smtplib.SMTPException, ValueError):
        pass


def require_transport_configuration(settings: Settings):
    if (settings.email_provider.lower() not in {"brevo", "smtp"} or not settings.smtp_host
            or settings.smtp_port not in {465, 587} or not settings.smtp_username
            or not settings.smtp_password or not settings.smtp_password.get_secret_value()
            or not settings.email_from):
        raise MailUnavailable("Email configuration is incomplete.")


def require_mail_configuration(settings: Settings):
    require_transport_configuration(settings)
    if not settings.otp_pepper or len(settings.otp_pepper.get_secret_value()) < 32:
        raise MailUnavailable("Email configuration is incomplete.")


def send_verification_email(settings: Settings, destination: str, code: str):
    send_email(settings, destination, "PBL6 - Mã xác minh email",
               f"Mã xác minh PBL6 của bạn là: {code}\n\n"
               "Mã hết hạn sau 5 phút. Không chia sẻ mã này cho người khác.\n"
               "Nếu bạn không đăng ký tài khoản này, hãy bỏ qua email.")


def send_verification_invitation(settings: Settings, destination: str, code: str, link: str):
    send_email(settings, destination, "PBL6 - Xác minh tài khoản mới",
               f"Quản trị viên đã tạo tài khoản PBL6 cho bạn.\n\n"
               f"Mở trang này và nhập mã xác minh:\n{link}\n\nMã: {code}\n\n"
               "Mã hết hạn sau 5 phút. Nếu hết hạn, bấm Gửi lại mã trên trang đó.\n"
               "Sau khi xác minh, đăng nhập bằng mật khẩu quản trị viên đã cấp, "
               "hoặc bấm Quên mật khẩu để tự đặt mật khẩu.\n"
               "Nếu bạn không biết về tài khoản này, hãy bỏ qua email.")


def send_password_reset_email(settings: Settings, destination: str, link: str):
    send_email(settings, destination, "PBL6 - Đặt lại mật khẩu",
               f"Mở liên kết này để đặt lại mật khẩu PBL6:\n{link}\n\n"
               "Liên kết hết hạn sau 15 phút và chỉ dùng được một lần.\n"
               "Nếu bạn không yêu cầu, hãy bỏ qua email. Mật khẩu của bạn không thay đổi.")


def send_email(settings: Settings, destination: str, subject: str, body: str, *, html: str | None = None):
    if html is None:
        require_mail_configuration(settings)
    else:
        require_transport_configuration(settings)
    message = EmailMessage()
    message["From"] = formataddr((settings.email_from_name, settings.email_from))
    message["To"] = destination
    message["Subject"] = subject
    message.set_content(body)
    if html is not None:
        message.add_alternative(html, subtype="html")

    channel = ACCOUNT_CHANNEL if html is None else NOTIFICATION_CHANNEL
    with channel.lock:
        submission_started = False
        try:
            smtp = channel.open(settings)
            submission_started = True
            refusals = smtp.send_message(message)
            channel.used_at = time.monotonic()
            if refusals:
                code, _ = next(iter(refusals.values()))
                raise MailDeliveryError("PENDING" if 400 <= code < 500 else "FAILED")
        except smtplib.SMTPRecipientsRefused as error:
            channel.close()
            code, _ = next(iter(error.recipients.values()), (550, b""))
            raise MailDeliveryError("PENDING" if 400 <= code < 500 else "FAILED") from None
        except smtplib.SMTPResponseException as error:
            channel.close()
            raise MailDeliveryError("PENDING" if 400 <= error.smtp_code < 500 else "FAILED") from None
        except (OSError, smtplib.SMTPException, ValueError):
            # Loss of the SMTP response after starting submission may mean that
            # Brevo accepted the message. Never automatically resend that case.
            channel.close()
            raise MailDeliveryError("UNKNOWN" if submission_started else "PENDING") from None
