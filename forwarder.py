"""Gmail forward logic for receipts."""

import base64
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.message import MIMEMessage
from email import policy
from email.parser import BytesParser
from typing import Any, Optional

from config import (
    CLASSIFICATION_BODY_LIMIT,
    DEST_EMAIL,
    RESEND_API_KEY,
    RESEND_FROM_EMAIL,
)


def _normalize_forward_subject(subject: str) -> str:
    """Strip existing Fwd: prefixes so we add it only once."""
    cleaned = subject.strip()
    while cleaned.lower().startswith("fwd:"):
        cleaned = cleaned[4:].strip()
    return f"Fwd: {cleaned}" if cleaned else "Fwd: No Subject"


def _strip_html(html: str) -> str:
    """Remove HTML tags for plain-text extraction."""
    return re.sub(r"<[^>]+>", " ", html).replace("&nbsp;", " ").strip()


# Tracking pixel patterns
_TRACKING_TERMS = ("open", "track", "pixel", "beacon", "analytics", "unsubscribe", "list-manage", "sendgrid", "mailchimp", "hubspot", "constantcontact")


def _is_tracking_pixel(img_tag: str) -> bool:
    """Check if an img tag is likely a tracking pixel."""
    lower = img_tag.lower()
    # 1x1 or hidden images
    if "width" in lower and "height" in lower:
        if re.search(r'width\s*=\s*["\']?1["\']?', lower) and re.search(r'height\s*=\s*["\']?1["\']?', lower):
            return True
    if "display:none" in lower or "display: none" in lower:
        return True
    if "width:1px" in lower or "height:1px" in lower:
        return True
    # Tracking domain in src
    src_match = re.search(r'src\s*=\s*["\']([^"\']+)["\']', lower)
    if src_match and any(t in src_match.group(1) for t in _TRACKING_TERMS):
        return True
    return False


def _sanitize_html(html: str) -> str:
    """Remove tracking pixels from HTML."""
    def replace_img(match):
        if _is_tracking_pixel(match.group(0)):
            return ""
        return match.group(0)

    return re.sub(r"<img[^>]*>", replace_img, html, flags=re.I | re.S)


def _sanitize_email_bytes(raw_bytes: bytes) -> bytes:
    """Parse email, strip tracking pixels from HTML parts, return sanitized bytes."""
    msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)

    def walk_and_sanitize(part):
        if part.get_content_maintype() == "multipart":
            for p in part.iter_parts():
                walk_and_sanitize(p)
        elif part.get_content_subtype() == "html":
            try:
                payload = part.get_payload(decode=True)
                if payload:
                    html = payload.decode("utf-8", errors="replace")
                    sanitized = _sanitize_html(html)
                    part.set_payload(sanitized.encode("utf-8"))
                    part.set_charset("utf-8")
            except Exception:
                pass

    walk_and_sanitize(msg)
    return msg.as_bytes()


def _decode_body(payload: dict) -> str:
    """Extract plain text body from Gmail message payload."""
    text = ""
    if "body" in payload and payload["body"].get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="replace")
        if payload.get("mimeType") == "text/html":
            return _strip_html(raw)
        return raw
    if "parts" in payload:
        for part in payload["parts"]:
            if part.get("body", {}).get("data"):
                raw = base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="replace")
                if part.get("mimeType") == "text/plain":
                    return raw
                if part.get("mimeType") == "text/html" and not text:
                    text = _strip_html(raw)
        return text
    return ""


def _forward_via_resend(
    subject: str,
    raw_rfc822_bytes: bytes,
    dest: str,
) -> None:
    """Send forwarded email via Resend (higher limits than Gmail)."""
    import resend

    resend.api_key = RESEND_API_KEY
    rfc822_b64 = base64.b64encode(raw_rfc822_bytes).decode("ascii")

    resend.Emails.send(
        {
            "from": RESEND_FROM_EMAIL,
            "to": [dest],
            "subject": subject,
            "text": "Automatically forwarded receipt.\n\n--- Original message attached ---\n",
            "attachments": [
                {"filename": "original.eml", "content": rfc822_b64},
            ],
        }
    )


def forward_message(
    service: Any,
    message_id: str,
    dest_email: Optional[str] = None,
    sender_email: Optional[str] = None,
) -> None:
    """
    Forward a Gmail message to the destination email.
    Uses Resend if RESEND_API_KEY is set (higher limits), otherwise Gmail.
    Preserves the original as an RFC822 attachment so attachments are included.
    """
    dest = dest_email or DEST_EMAIL

    # Get full message in RFC822 format for forwarding
    msg = service.users().messages().get(
        userId="me",
        id=message_id,
        format="raw",
    ).execute()

    raw_bytes = base64.urlsafe_b64decode(msg["raw"])

    # Parse to get subject for the forward (avoid Fwd: Fwd: Fwd: ...)
    parsed = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    subject = parsed.get("Subject", "No Subject")
    forward_subject = _normalize_forward_subject(subject)

    # Sanitize: remove tracking pixels from HTML parts
    sanitized_bytes = _sanitize_email_bytes(raw_bytes)
    parsed_sanitized = BytesParser(policy=policy.default).parsebytes(sanitized_bytes)

    if RESEND_API_KEY:
        # Send via Resend (higher limits)
        _forward_via_resend(forward_subject, sanitized_bytes, dest)
        return

    # Fallback: send via Gmail
    if not sender_email:
        profile = service.users().getProfile(userId="me").execute()
        sender_email = profile.get("emailAddress", "noreply@localhost")

    forward_msg = MIMEMultipart()
    forward_msg["To"] = dest
    forward_msg["Subject"] = forward_subject
    forward_msg["From"] = sender_email
    forward_msg.attach(MIMEText("Automatically forwarded receipt.\n\n--- Original message ---\n", "plain"))
    forward_msg.attach(MIMEMessage(parsed_sanitized))

    raw_forward = base64.urlsafe_b64encode(forward_msg.as_bytes()).decode("utf-8")
    service.users().messages().send(
        userId="me",
        body={"raw": raw_forward},
    ).execute()


def get_body_snippet(payload: dict, limit: Optional[int] = None) -> str:
    """Extract a text snippet from the message for classification."""
    return _decode_body(payload)[: (limit or CLASSIFICATION_BODY_LIMIT)]
