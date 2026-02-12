# Deployment Guide: AI Email Receipt Forwarder

## Option A: Polling mode (recommended for initial setup)

Uses Cloud Scheduler to trigger an HTTP function every 5–15 minutes. Simpler to set up than Pub/Sub.

### 1. Create GCS bucket for function source (optional)

```bash
export PROJECT_ID=your-project-id
export REGION=us-central1
gcloud config set project $PROJECT_ID
```

### 2. Deploy the HTTP-triggered function

```bash
gcloud functions deploy receipt_forwarder_http \
  --gen2 \
  --runtime=python311 \
  --region=$REGION \
  --source=. \
  --entry-point=http_receipt_forwarder \
  --trigger-http \
  --allow-unauthenticated \
  --set-env-vars "DEST_EMAIL=spyce@receipts.kick.co" \
  --set-secrets "OPENAI_API_KEY=openai-api-key:latest"
```

**Note**: Create the secret first:

```bash
echo -n "sk-your-openai-key" | gcloud secrets create openai-api-key --data-file=-
```

### 3. Gmail credentials for Cloud Function

The function needs Gmail OAuth tokens. Options:

**A) Embed token in Secret Manager** (for single mailbox):

```bash
# After running local OAuth flow, token.json is created
gcloud secrets create gmail-token --data-file=token.json
```

Then add to the deploy command:

```bash
--set-secrets "OPENAI_API_KEY=openai-api-key:latest,GMAIL_TOKEN_JSON=gmail-token:latest"
```

You'll need to update `main.py` to read the token from the secret when `GMAIL_TOKEN_PATH` is not available. Alternatively, bake `token.json` into the deployment (not recommended for production).

**B) Service account with domain-wide delegation** (for Google Workspace):

1. Create a service account in the project
2. Enable domain-wide delegation in Google Admin Console
3. Store the service account key JSON in Secret Manager
4. Set `GCP_SERVICE_ACCOUNT_KEY` (JSON string) and `GMAIL_DELEGATED_USER` (email to monitor) as env vars

### 4. Cloud Scheduler

```bash
# Get the function URL after deploy
gcloud functions describe receipt_forwarder_http --gen2 --region=$REGION --format="value(serviceConfig.uri)"

# Create scheduler job (every 10 minutes)
gcloud scheduler jobs create http receipt-forwarder-poll \
  --location=$REGION \
  --schedule="*/10 * * * *" \
  --uri="https://YOUR_REGION-YOUR_PROJECT.cloudfunctions.net/receipt_forwarder_http" \
  --http-method=GET
```

---

## Option B: Pub/Sub mode (real-time)

### 1. Create Pub/Sub topic

```bash
export TOPIC_NAME=gmail-receipt-forwarder
gcloud pubsub topics create $TOPIC_NAME
```

### 2. Grant Gmail publish permission

```bash
gcloud pubsub topics add-iam-policy-binding $TOPIC_NAME \
  --member="serviceAccount:gmail-api-push@system.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

### 3. Create GCS bucket for history state

```bash
export BUCKET_NAME=receipt-forwarder-state-${PROJECT_ID}
gsutil mb -l $REGION gs://$BUCKET_NAME
```

### 4. Set up Gmail watch

Run this script once (or via a setup Cloud Function):

```python
# setup_watch.py
import json
import os
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from google.cloud import storage

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
TOKEN_PATH = "token.json"
CREDENTIALS_PATH = "credentials.json"

def main():
    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    service = build("gmail", "v1", credentials=creds)
    topic = f"projects/{os.environ['PROJECT_ID']}/topics/gmail-receipt-forwarder"
    result = service.users().watch(userId="me", body={"topicName": topic}).execute()
    history_id = result["historyId"]
    exp = result["expiration"]

    # Prime GCS for the Cloud Function
    bucket = storage.Client().bucket(os.environ["HISTORY_STATE_BUCKET"])
    blob = bucket.blob("gmail-watch/history_id.json")
    blob.upload_from_string(json.dumps({"historyId": str(history_id)}), content_type="application/json")

    print(f"Watch set until {exp}. HistoryId: {history_id}")
```

### 5. Deploy Pub/Sub-triggered function

```bash
gcloud functions deploy receipt_forwarder_pubsub \
  --gen2 \
  --runtime=python311 \
  --region=$REGION \
  --source=. \
  --entry-point=gmail_receipt_forwarder \
  --trigger-topic=$TOPIC_NAME \
  --set-env-vars "DEST_EMAIL=spyce@receipts.kick.co,HISTORY_STATE_BUCKET=$BUCKET_NAME" \
  --set-secrets "OPENAI_API_KEY=openai-api-key:latest"
```

### 6. Renew watch (runs every 7 days)

Gmail watch expires after ~7 days. Create a Cloud Scheduler job to renew:

```bash
# HTTP endpoint that runs setup_watch logic
gcloud scheduler jobs create http renew-gmail-watch \
  --location=$REGION \
  --schedule="0 0 * * 0" \
  --uri="https://your-renew-endpoint/..."
```

---

## Verification

1. Send a test receipt (e.g., order confirmation) to the monitored mailbox
2. Wait for the next poll or Pub/Sub trigger
3. Check `spyce@receipts.kick.co` for the forwarded message
4. Send a test "please send me a receipt" email — it should NOT be forwarded
