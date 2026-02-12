"""
Cloud Function entry point for the Email Receipt Forwarder.

Supports two triggers:
1. Pub/Sub: Gmail watch publishes history notifications to a topic
2. HTTP: Polling mode (e.g., from Cloud Scheduler) - fetches recent messages
"""

import base64
import json
import logging
import os
from typing import Any, Optional

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from googleapiclient.discovery import build

from classifier import classify_email
from config import (
    DEST_EMAIL,
    FORWARD_LIMIT_BUCKET,
    FORWARD_LIMIT_OBJECT,
    GMAIL_CREDENTIALS_PATH,
    GMAIL_TOKEN_PATH,
    HISTORY_STATE_BUCKET,
    HISTORY_STATE_OBJECT,
    MAX_FORWARDS_PER_DAY,
    MESSAGES_PER_RUN,
    PROCESSED_LABEL,
)
from forwarder import forward_message, get_body_snippet

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# OAuth scopes for Gmail (modify=read+labels, send=forward)
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]


def _get_header(headers: list[dict], name: str) -> str:
    """Extract a header value from Gmail message headers."""
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


def _get_gmail_service() -> Any:
    """Build Gmail API service with OAuth credentials."""
    creds = None

    # Prefer token - from file or from env (Secret Manager)
    token_json = os.environ.get("GMAIL_TOKEN_JSON")
    if token_json:
        try:
            creds = Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)
        except Exception as e:
            logger.warning("GMAIL_TOKEN_JSON invalid: %s", e)
            creds = None
    elif os.path.exists(GMAIL_TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(GMAIL_TOKEN_PATH, SCOPES)
    else:
        creds = None

    # If no token or expired, try service account with domain-wide delegation
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        elif os.path.exists(GMAIL_CREDENTIALS_PATH):
            # OAuth client (credentials.json from Google Cloud Console)
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_secrets_file(GMAIL_CREDENTIALS_PATH, SCOPES)
            creds = flow.run_local_server(port=0)
            with open(GMAIL_TOKEN_PATH, "w") as f:
                f.write(creds.to_json())
        else:
            # Try env vars for Cloud Function: SERVICE_ACCOUNT_KEY (JSON) + DELEGATED_USER
            sa_key = os.environ.get("GCP_SERVICE_ACCOUNT_KEY")
            delegated_user = os.environ.get("GMAIL_DELEGATED_USER")
            if sa_key and delegated_user:
                info = json.loads(sa_key)
                creds = service_account.Credentials.from_service_account_info(
                    info, scopes=SCOPES
                ).with_subject(delegated_user)
            else:
                raise RuntimeError(
                    "No Gmail credentials. Provide credentials.json + token.json, "
                    "or GCP_SERVICE_ACCOUNT_KEY + GMAIL_DELEGATED_USER env vars."
                )

    return build("gmail", "v1", credentials=creds)


def _process_message(service: Any, message_id: str, *, skip_forward: bool = False) -> bool:
    """
    Fetch a message, classify it, and forward if it's a receipt sent to us (unless skip_forward).
    Returns True if the message was forwarded (or would have been forwarded if not skipped).
    """
    msg = service.users().messages().get(
        userId="me",
        id=message_id,
        format="full",
    ).execute()

    headers = msg.get("payload", {}).get("headers", [])
    payload = msg.get("payload", {})

    subject = _get_header(headers, "Subject")
    if subject.strip().lower().startswith("fwd:"):
        # Already a forward - we've probably already sent it, skip
        return False

    body_snippet = get_body_snippet(payload)
    if not body_snippet and not subject:
        # Skip empty messages
        return False

    try:
        should_forward = classify_email(headers, body_snippet)
    except Exception as e:
        logger.warning("Classification failed for message %s: %s", message_id, e)
        return False

    if should_forward:
        if not skip_forward:
            forward_message(service, message_id, dest_email=DEST_EMAIL)
            logger.info("Forwarded message %s (receipt)", message_id)
        return True
    return False


def _get_last_history_id() -> Optional[str]:
    """Read last history ID from GCS (for Pub/Sub mode)."""
    if not HISTORY_STATE_BUCKET:
        return None
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(HISTORY_STATE_BUCKET)
        blob = bucket.blob(HISTORY_STATE_OBJECT)
        data = json.loads(blob.download_as_string().decode("utf-8"))
        return data.get("historyId")
    except Exception as e:
        logger.warning("Could not read history state: %s", e)
        return None


def _save_history_id(history_id: str) -> None:
    """Save history ID to GCS for next Pub/Sub invocation."""
    if not HISTORY_STATE_BUCKET:
        return
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(HISTORY_STATE_BUCKET)
        blob = bucket.blob(HISTORY_STATE_OBJECT)
        blob.upload_from_string(
            json.dumps({"historyId": history_id}),
            content_type="application/json",
        )
    except Exception as e:
        logger.warning("Could not save history state: %s", e)


def _get_new_message_ids_from_history(service: Any, history_id: str) -> list[str]:
    """Fetch message IDs of new messages since the given history ID."""
    message_ids = []
    page_token = None

    try:
        while True:
            result = service.users().history().list(
                userId="me",
                startHistoryId=history_id,
                historyTypes=["messageAdded"],
                pageToken=page_token,
            ).execute()

            for entry in result.get("history", []):
                for msg_added in entry.get("messagesAdded", []):
                    msg = msg_added.get("message", {})
                    if msg.get("id"):
                        message_ids.append(msg["id"])

            page_token = result.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        # 404 = historyId too old, need full sync
        logger.warning("history.list failed (historyId may be expired): %s", e)
        return []

    return message_ids


def _get_or_create_processed_label(service: Any) -> str:
    """Get or create the processed label; return its ID."""
    for label in service.users().labels().list(userId="me").execute().get("labels", []):
        if label.get("name") == PROCESSED_LABEL:
            return label["id"]
    created = service.users().labels().create(
        userId="me",
        body={"name": PROCESSED_LABEL, "labelListVisibility": "labelHide", "messageListVisibility": "hide"},
    ).execute()
    return created["id"]


def _get_unprocessed_message_ids(service: Any, max_results: Optional[int] = None) -> list[str]:
    """Fetch IDs of recent messages not yet processed (polling mode)."""
    result = service.users().messages().list(
        userId="me",
        q=f"-label:{PROCESSED_LABEL}",
        maxResults=max_results or MESSAGES_PER_RUN,
    ).execute()
    return [m["id"] for m in result.get("messages", [])]


def _mark_as_processed(service: Any, message_id: str, label_id: str) -> None:
    """Add processed label to a message."""
    service.users().messages().modify(
        userId="me",
        id=message_id,
        body={"addLabelIds": [label_id]},
    ).execute()


def _get_today_forward_count() -> int:
    """Read today's forward count from GCS (UTC date)."""
    if not FORWARD_LIMIT_BUCKET:
        return 0
    try:
        from datetime import datetime, timezone

        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(FORWARD_LIMIT_BUCKET)
        blob = bucket.blob(FORWARD_LIMIT_OBJECT)
        data = json.loads(blob.download_as_string().decode("utf-8"))
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if data.get("date") == today:
            return data.get("count", 0)
        return 0
    except Exception as e:
        logger.warning("Could not read forward limit state: %s", e)
        return 0


def _increment_forward_count() -> None:
    """Increment today's forward count in GCS."""
    if not FORWARD_LIMIT_BUCKET:
        return
    try:
        from datetime import datetime, timezone

        from google.cloud import storage

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        count = _get_today_forward_count()
        count += 1

        client = storage.Client()
        bucket = client.bucket(FORWARD_LIMIT_BUCKET)
        blob = bucket.blob(FORWARD_LIMIT_OBJECT)
        blob.upload_from_string(
            json.dumps({"date": today, "count": count}),
            content_type="application/json",
        )
    except Exception as e:
        logger.warning("Could not save forward limit state: %s", e)


def process_pubsub(pubsub_data: dict) -> None:
    """Handle Pub/Sub payload from Gmail watch."""
    # Gmail publishes: {"emailAddress": "...", "historyId": "12345"}
    data = pubsub_data.get("data")
    if not data:
        logger.warning("No data in Pub/Sub message")
        return

    try:
        decoded = base64.b64decode(data).decode("utf-8")
        payload = json.loads(decoded)
    except Exception as e:
        logger.error("Failed to decode Pub/Sub payload: %s", e)
        return

    new_history_id = payload.get("historyId")
    if not new_history_id:
        logger.warning("No historyId in Gmail notification")
        return

    # Use persisted last historyId for history.list (notification's historyId is current state)
    last_history_id = _get_last_history_id()
    if not last_history_id:
        logger.warning(
            "No persisted historyId. Set up watch and prime HISTORY_STATE_BUCKET first."
        )
        _save_history_id(new_history_id)  # Prime for next time
        return

    service = _get_gmail_service()
    message_ids = _get_new_message_ids_from_history(service, last_history_id)

    for msg_id in message_ids:
        try:
            _process_message(service, msg_id)
        except Exception as e:
            logger.exception("Error processing message %s: %s", msg_id, e)

    _save_history_id(new_history_id)


def process_polling() -> dict:
    """Process recent messages (for HTTP-triggered polling)."""
    service = _get_gmail_service()
    label_id = _get_or_create_processed_label(service)
    message_ids = _get_unprocessed_message_ids(service)

    forwarded = 0
    today_count = _get_today_forward_count()
    for msg_id in message_ids:
        try:
            skip = (today_count + forwarded) >= MAX_FORWARDS_PER_DAY
            if _process_message(service, msg_id, skip_forward=skip):
                if not skip:
                    forwarded += 1
                    _increment_forward_count()
            _mark_as_processed(service, msg_id, label_id)
        except Exception as e:
            logger.exception("Error processing message %s: %s", msg_id, e)
            try:
                _mark_as_processed(service, msg_id, label_id)
            except Exception:
                pass

    return {"processed": len(message_ids), "forwarded": forwarded}


def gmail_receipt_forwarder(event: dict, context: Any) -> None:
    """
    Cloud Function entry point (Pub/Sub trigger).

    For Google Cloud Functions (1st gen), event is the Pub/Sub message.
    For 2nd gen / Eventarc, structure may differ - handle both.
    """
    # Pub/Sub message structure
    if "data" in event:
        process_pubsub(event)
        return

    # Wrapped format (2nd gen / Eventarc)
    if "message" in event:
        msg = event["message"]
        data = msg.get("data")
        if data:
            process_pubsub({"data": data})
        return

    logger.warning("Unknown event format: %s", list(event.keys()))


def http_receipt_forwarder(request: Any) -> tuple[str, int]:
    """
    HTTP-triggered Cloud Function for polling mode.
    Call from Cloud Scheduler or manually.
    Accepts Flask Request (gen2) or no args.
    """
    try:
        result = process_polling()
        return (json.dumps(result), 200)
    except Exception as e:
        logger.exception("Polling failed: %s", e)
        return (json.dumps({"error": str(e)}), 500)


if __name__ == "__main__":
    # Local testing: run polling mode
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "poll":
        result = process_polling()
        print(json.dumps(result, indent=2))
    else:
        print("Usage: python main.py poll")
        print("  Or deploy as Cloud Function and trigger via Pub/Sub or HTTP.")
