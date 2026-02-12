"""AI classification for determining if an email is a receipt sent TO us vs a request FOR a receipt."""

import json
import os
import re
from typing import Optional

from openai import OpenAI

from config import CLASSIFICATION_BODY_LIMIT, OPENAI_MODEL


def _get_header(headers: list[dict], name: str) -> str:
    """Extract a header value from Gmail message headers."""
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


def is_receipt_sent_to_us(
    subject: str,
    from_addr: str,
    body_snippet: str,
    api_key: Optional[str] = None,
    to_addr: str = "",
) -> bool:
    """
    Classify whether an email is a receipt/invoice SENT TO the company,
    vs someone asking the company FOR a receipt.

    Returns True if the email should be forwarded (it's a receipt sent to us).
    """
    client = OpenAI(api_key=api_key or os.environ.get("OPENAI_API_KEY"))

    prompt = f"""You are classifying business emails for an accounting inbox. Forward ONLY receipts for EXPENSES (things the company paid for). Do NOT forward receipts for INCOME (payments the company received from customers).

FORWARD (expenses - company paid for something):
- Vendor invoices, supplier bills
- Purchase confirmations (company bought from Amazon, office supplies, etc.)
- Subscription receipts (software, services the company pays for)
- "Your order #1234 has been confirmed" (company placed the order)
- "Invoice attached for services rendered" (company was billed)

DO NOT FORWARD:
- Payment confirmations for money the company RECEIVED from customers (Stripe/Square "payment received", "You received $X from...")
- Receipts the company SENT to customers (copies of customer-facing receipts)
- Confirmations of payments the company processed (outgoing to customers)
- "Please send me a receipt" / "Can you email me an invoice?" (requests for receipts)
- Any customer-facing receipt or income-related confirmation

Email to classify:
From: {from_addr}
To: {to_addr}
Subject: {subject}

Body (excerpt):
{body_snippet[:CLASSIFICATION_BODY_LIMIT]}

Respond with ONLY a JSON object: {{"forward": true}} or {{"forward": false}}
No other text."""

    try:
        response = client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
        content = response.choices[0].message.content.strip()
        # Prefer explicit "forward": true/false (robust to extra keys or markdown)
        if '"forward": true' in content or '"forward":True' in content:
            return True
        if '"forward": false' in content or '"forward":False' in content:
            return False
        # Try to parse JSON object
        try:
            json_match = re.search(r"\{[^}]+\}", content)
            if json_match:
                data = json.loads(json_match.group())
                return bool(data.get("forward", False))
        except json.JSONDecodeError:
            pass
        if "true" in content.lower():
            return True
        return False
    except Exception as e:
        # On classification failure, do not forward (fail closed)
        raise RuntimeError(f"Classification failed: {e}") from e


def classify_email(
    headers: list[dict],
    body_snippet: str,
    api_key: Optional[str] = None,
) -> bool:
    """
    Classify a Gmail message from its headers and body snippet.
    Returns True if the email should be forwarded as a receipt.
    """
    subject = _get_header(headers, "Subject")
    from_addr = _get_header(headers, "From")
    to_addr = _get_header(headers, "To")
    return is_receipt_sent_to_us(subject, from_addr, body_snippet, api_key=api_key, to_addr=to_addr)
