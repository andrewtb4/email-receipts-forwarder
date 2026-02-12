# Get the Receipt Forwarder Live (Standalone Service)

Follow these steps in order. Uses **polling mode**: a Cloud Function runs every 10 minutes and checks for new mail.

---

## Prerequisites

- Google Cloud project with billing enabled
- `gcloud` CLI installed and logged in (`gcloud auth login`)
- `credentials.json` in the project folder (OAuth client from Cloud Console)
- OpenAI API key

---

## Step 1: One-time Gmail login (create `token.json`)

Run the OAuth flow once so the app can access Gmail. A browser will open.

```bash
cd "/Users/andrewtb4/Email Receipts Forwarder For Accounting"
export OPENAI_API_KEY="sk-your-openai-key"   # optional for this step
python3 -c "
from main import _get_gmail_service
_get_gmail_service()
print('Done. token.json was created.')
"
```

Sign in with the **Gmail account you want to monitor**. After that, `token.json` will be in the project folder.

---

## Step 2: Enable APIs and set project

```bash
export PROJECT_ID=your-google-cloud-project-id
export REGION=us-central1

gcloud config set project $PROJECT_ID

gcloud services enable cloudfunctions.googleapis.com
gcloud services enable cloudbuild.googleapis.com
gcloud services enable secretmanager.googleapis.com
gcloud services enable run.googleapis.com
gcloud services enable eventarc.googleapis.com
```

---

## Step 3: Create secrets (OpenAI key + Gmail token)

```bash
# OpenAI (paste your key when prompted, or use a file)
echo -n "sk-your-openai-key-here" | gcloud secrets create openai-api-key --data-file=-

# Gmail token (from the token.json you created in Step 1)
gcloud secrets create gmail-token --data-file=token.json
```

If a secret already exists, use a new version:

```bash
echo -n "sk-your-key" | gcloud secrets versions add openai-api-key --data-file=-
gcloud secrets versions add gmail-token --data-file=token.json
```

---

## Step 4: Grant the function permission to read secrets

Gen2 functions use the default App Engine service account. Grant it access to the secrets:

```bash
export SA_EMAIL="${PROJECT_ID}@appspot.gserviceaccount.com"

gcloud secrets add-iam-policy-binding openai-api-key \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"

gcloud secrets add-iam-policy-binding gmail-token \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"
```

---

## Step 5: Deploy the Cloud Function

From the project directory:

```bash
cd "/Users/andrewtb4/Email Receipts Forwarder For Accounting"

gcloud functions deploy receipt_forwarder_http \
  --gen2 \
  --runtime=python311 \
  --region=$REGION \
  --source=. \
  --entry-point=http_receipt_forwarder \
  --trigger-http \
  --allow-unauthenticated \
  --set-env-vars "DEST_EMAIL=spyce@receipts.kick.co" \
  --set-secrets "OPENAI_API_KEY=openai-api-key:latest,GMAIL_TOKEN_JSON=gmail-token:latest"
```

Note: Gen2 injects secret **values** into the env vars, so `GMAIL_TOKEN_JSON` will contain the token JSON string (what the code expects).

---

## Step 6: Get the function URL and create the schedule

```bash
# Get the URL
FUNCTION_URL=$(gcloud functions describe receipt_forwarder_http --gen2 --region=$REGION --format="value(serviceConfig.uri)")
echo "Function URL: $FUNCTION_URL"

# Trigger every 10 minutes
gcloud scheduler jobs create http receipt-forwarder-poll \
  --location=$REGION \
  --schedule="*/10 * * * *" \
  --uri="$FUNCTION_URL" \
  --http-method=GET
```

If the job already exists, update it:

```bash
gcloud scheduler jobs update http receipt-forwarder-poll \
  --location=$REGION \
  --uri="$FUNCTION_URL"
```

---

## Step 7: Verify

1. Send a **receipt-like** email to the monitored Gmail (e.g. forward a real order confirmation, or send one with subject “Your order #1234 is confirmed”).
2. Wait up to 10 minutes (or trigger the job once manually from Cloud Console → Cloud Scheduler → Run now).
3. Check **spyce@receipts.kick.co** for the forwarded message.
4. Send an email like “Please send me a receipt” to the same mailbox — it should **not** be forwarded.

---

## Summary

| What                | Where / How                                      |
|---------------------|---------------------------------------------------|
| Runs as             | Cloud Function (HTTP), triggered by Cloud Scheduler |
| Schedule            | Every 10 minutes                                 |
| Monitored mailbox   | The Gmail account you signed into in Step 1      |
| Destination         | spyce@receipts.kick.co                            |
| Secrets             | OpenAI key + Gmail token in Secret Manager       |

---

## Optional: restrict who can call the function

Right now the HTTP function is `--allow-unauthenticated`. To lock it down:

1. Deploy with `--no-allow-unauthenticated`.
2. Give the Cloud Scheduler job an OIDC token or use a VPC / private trigger.

See [Cloud Functions authentication](https://cloud.google.com/functions/docs/securing/authenticating) for details.
