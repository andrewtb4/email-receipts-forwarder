"""Configuration for the Email Receipt Forwarder."""

import os

# Destination for forwarded receipts
DEST_EMAIL = os.environ.get("DEST_EMAIL", "spyce@receipts.kick.co")

# OpenAI model for classification (gpt-4o-mini is cost-effective)
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

# Max characters of email body to send for classification
CLASSIFICATION_BODY_LIMIT = int(os.environ.get("CLASSIFICATION_BODY_LIMIT", "500"))

# Gmail OAuth token path (for Cloud Function, use Secret Manager or env)
GMAIL_CREDENTIALS_PATH = os.environ.get("GMAIL_CREDENTIALS_PATH", "credentials.json")
GMAIL_TOKEN_PATH = os.environ.get("GMAIL_TOKEN_PATH", "token.json")

# Pub/Sub topic for Gmail watch (set when deploying)
GMAIL_PUBSUB_TOPIC = os.environ.get("GMAIL_PUBSUB_TOPIC", "")

# GCS bucket for persisting historyId (required for Pub/Sub mode)
HISTORY_STATE_BUCKET = os.environ.get("HISTORY_STATE_BUCKET", "")
HISTORY_STATE_OBJECT = os.environ.get("HISTORY_STATE_OBJECT", "gmail-watch/history_id.json")

# Gmail label for processed messages (polling mode - avoids reprocessing)
PROCESSED_LABEL = os.environ.get("PROCESSED_LABEL", "ReceiptForwarderProcessed")

# Daily cap on forwards (resets at midnight UTC)
MAX_FORWARDS_PER_DAY = int(os.environ.get("MAX_FORWARDS_PER_DAY", "1000"))

# GCS bucket for persisting daily forward count (required for daily limit)
FORWARD_LIMIT_BUCKET = os.environ.get("FORWARD_LIMIT_BUCKET", "")
FORWARD_LIMIT_OBJECT = os.environ.get("FORWARD_LIMIT_OBJECT", "forward_limit/daily_count.json")

# Resend (optional - higher sending limits than Gmail)
# When set, forwards are sent via Resend instead of Gmail
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
RESEND_FROM_EMAIL = os.environ.get("RESEND_FROM_EMAIL", "drew@spycemedia.com")

# Messages to fetch and process per run (100 when using Resend for bulk)
MESSAGES_PER_RUN = int(os.environ.get("MESSAGES_PER_RUN", "100"))
