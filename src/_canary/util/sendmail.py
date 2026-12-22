# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Email sending utilities for canary notifications.

Provides ``sendmail`` (tries multiple SMTP hosts), ``create_message``,
and ``get_sender_address``.  Raises ``SendMailError`` if no host succeeds.
"""

import os
import pwd
import smtplib
import socket
import traceback
from email.mime.text import MIMEText
from getpass import getuser
from io import StringIO

#: Comma-separated SMTP servers (``host`` or ``host:port``), tried in order.
SMTP_HOSTS_ENV = "CANARY_SMTP_HOSTS"


def smtp_hosts() -> list[str]:
    """The SMTP servers to try: those of ``CANARY_SMTP_HOSTS``, else ``localhost``."""
    hosts = [host.strip() for host in os.getenv(SMTP_HOSTS_ENV, "").split(",") if host.strip()]
    return hosts or ["localhost"]


def sendmail(sendaddr, recvaddrs, subject, content, *, subtype="plain", user=None):
    """Send an email to addresses in recvaddrs

    Args:
      sendaddr: The sending address. If None, it will be set to the user name of this
        process is user @ the current machine.
      recvaddrs: Either a single email address (string), or list of email addresses.
      subtype: subtype sent to MIMEText. Use "html" for sending content that
        contains html (but do not include <html><body> at the beginning and
        </body></html> at the end).
      user: If sendaddr is None, user is the user name used in the sendaddr. If
        None, user will be determined

    Raises:
      SendMailError: if email could not be sent

    """
    user = user or getuser()
    sendaddr = sendaddr or get_sender_address(user=user)
    message = create_message(content, subtype)
    message["Subject"] = subject

    message["From"] = sendaddr
    name = pwd.getpwnam(user).pw_gecos
    FROM = f"{name} <{sendaddr}>"

    if isinstance(recvaddrs, str):
        recvaddrs = [recvaddrs]
    message["To"] = ", ".join(recvaddrs)
    TO = list(recvaddrs)

    error = ""
    for host in smtp_hosts():
        try:
            server = smtplib.SMTP(host)
            server.sendmail(FROM, TO, message.as_string())
            server.quit()
        except Exception:
            sio = StringIO()
            traceback.print_exc(50, sio)
            error += f"{host}:\n{sio.getvalue()}\n"
        else:
            break
    else:
        raise SendMailError(recvaddrs, error)


def create_message(content, subtype):
    """Build a ``MIMEText`` message, wrapping HTML content if needed.

    Args:
        content: Email body text.
        subtype: MIME subtype (``"plain"`` or ``"html"``).

    Returns:
        A ``MIMEText`` message object.
    """
    if subtype == "html" and "<html>" not in content:
        body = f"""\
<html>
<body>
{content}
</body>
</html>"""
    else:
        body = content
    return MIMEText(body, subtype)


def get_sender_address(*, user=None):
    """Construct a sender email address from the current user and FQDN.

    Args:
        user: Username to use; defaults to the current process owner.

    Returns:
        Email address string in the form ``user@fqdn``.

    Raises:
        Exception: If the username cannot be determined.
    """
    user = user or getuser()
    if user is None:  # pragma: no cover
        raise Exception("could not determine user name of this process")
    machine = socket.getfqdn()
    return f"{user}@{machine}"


class SendMailError(Exception):
    """Raised when ``sendmail`` cannot deliver the message via any SMTP host."""

    def __init__(self, recvaddrs, error):
        message = StringIO()
        message.write(
            "Received the following error when attempting to send email to {0}:\n{1}".format(
                ",".join(recvaddrs), error
            )
        )
        super(SendMailError, self).__init__(message.getvalue())

    pass
