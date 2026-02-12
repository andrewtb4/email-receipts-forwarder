#!/usr/bin/env python3
"""
One-time script to remove the ReceiptForwarderProcessed label from all messages.
Run this to reprocess emails (e.g. after changing sender from receipts@ to drew@).
Usage: python3 reset_processed.py
"""

import os
import sys

# Add project root for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
TOKEN_PATH = os.environ.get("GMAIL_TOKEN_PATH", "token.json")
CREDENTIALS_PATH = os.environ.get("GMAIL_CREDENTIALS_PATH", "credentials.json")
PROCESSED_LABEL = os.environ.get("PROCESSED_LABEL", "ReceiptForwarderProcessed")


def main():
    if not os.path.exists(TOKEN_PATH):
        print(f"Error: {TOKEN_PATH} not found. Run OAuth flow first.")
        sys.exit(1)

    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    service = build("gmail", "v1", credentials=creds)

    # Find the label ID
    label_id = None
    for label in service.users().labels().list(userId="me").execute().get("labels", []):
        if label.get("name") == PROCESSED_LABEL:
            label_id = label["id"]
            break

    if not label_id:
        print(f"Label '{PROCESSED_LABEL}' not found. Nothing to reset.")
        sys.exit(0)

    # Get all messages with the label
    count = 0
    page_token = None
    while True:
        result = service.users().messages().list(
            userId="me",
            labelIds=[label_id],
            maxResults=100,
            pageToken=page_token,
        ).execute()
        messages = result.get("messages", [])
        for msg in messages:
            service.users().messages().modify(
                userId="me",
                id=msg["id"],
                body={"removeLabelIds": [label_id]},
            ).execute()
            count += 1
            if count % 10 == 0:
                print(f"Reset {count} messages...")
        page_token = result.get("nextPageToken")
        if not page_token:
            break

    print(f"Done. Removed label from {count} messages.")
    print("The next forwarder run will reprocess them and send from drew@spycemedia.com")


if __name__ == "__main__":
    main()
