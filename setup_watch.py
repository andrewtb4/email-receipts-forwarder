#!/usr/bin/env python3
"""
One-time script to set up Gmail watch for Pub/Sub mode.
Run locally after OAuth flow (token.json exists).

Prerequisites:
  - credentials.json, token.json
  - GCP project with Pub/Sub topic created
  - Gmail granted publish permission on the topic
  - HISTORY_STATE_BUCKET env var set

Usage:
  export PROJECT_ID=your-project-id
  export HISTORY_STATE_BUCKET=your-bucket-name
  export GMAIL_PUBSUB_TOPIC=projects/PROJECT_ID/topics/gmail-receipt-forwarder
  python setup_watch.py
"""

import json
import os
import sys

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from google.cloud import storage

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
TOKEN_PATH = os.environ.get("GMAIL_TOKEN_PATH", "token.json")
CREDENTIALS_PATH = os.environ.get("GMAIL_CREDENTIALS_PATH", "credentials.json")


def main():
    project_id = os.environ.get("PROJECT_ID")
    bucket_name = os.environ.get("HISTORY_STATE_BUCKET")
    topic = os.environ.get("GMAIL_PUBSUB_TOPIC") or (
        f"projects/{project_id}/topics/gmail-receipt-forwarder" if project_id else ""
    )

    if not topic:
        print("Set GMAIL_PUBSUB_TOPIC or PROJECT_ID")
        sys.exit(1)
    if not bucket_name:
        print("Set HISTORY_STATE_BUCKET")
        sys.exit(1)
    if not os.path.exists(TOKEN_PATH):
        print(f"Run OAuth flow first (create {TOKEN_PATH})")
        sys.exit(1)

    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    service = build("gmail", "v1", credentials=creds)

    result = service.users().watch(userId="me", body={"topicName": topic}).execute()
    history_id = result["historyId"]
    expiration = result["expiration"]

    # Prime GCS for the Cloud Function
    client = storage.Client(project=project_id)
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(os.environ.get("HISTORY_STATE_OBJECT", "gmail-watch/history_id.json"))
    blob.upload_from_string(
        json.dumps({"historyId": str(history_id)}),
        content_type="application/json",
    )

    print(f"Watch set until {expiration}")
    print(f"HistoryId: {history_id}")
    print(f"State saved to gs://{bucket_name}/{blob.name}")


if __name__ == "__main__":
    main()
