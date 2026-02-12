#!/bin/bash
# Deploy Receipt Forwarder to Google Cloud
# Run: export OPENAI_API_KEY="sk-your-key" && ./deploy.sh

set -e

PROJECT_ID="${PROJECT_ID:-receipt-forwarder}"
REGION="${REGION:-us-central1}"

if [ -z "$OPENAI_API_KEY" ]; then
  echo "Error: Set OPENAI_API_KEY environment variable first."
  echo "  export OPENAI_API_KEY=\"sk-your-openai-key\""
  exit 1
fi

if [ ! -f token.json ]; then
  echo "Error: token.json not found. Run 'python3 main.py poll' first to complete OAuth."
  exit 1
fi

echo "Deploying to project: $PROJECT_ID, region: $REGION"

# 1. Set project
gcloud config set project $PROJECT_ID
COMPUTE_SA=$(gcloud projects describe $PROJECT_ID --format="value(projectNumber)")-compute@developer.gserviceaccount.com
SA_EMAIL="${PROJECT_ID}@appspot.gserviceaccount.com"

# 2. Enable APIs
echo "Enabling APIs..."
gcloud services enable cloudfunctions.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com run.googleapis.com eventarc.googleapis.com storage.googleapis.com storage-api.googleapis.com --quiet

# 3. Create or update secrets
echo "Creating secrets..."
if gcloud secrets describe openai-api-key --project=$PROJECT_ID &>/dev/null; then
  echo -n "$OPENAI_API_KEY" | gcloud secrets versions add openai-api-key --data-file=-
else
  echo -n "$OPENAI_API_KEY" | gcloud secrets create openai-api-key --data-file=-
fi

if gcloud secrets describe gmail-token --project=$PROJECT_ID &>/dev/null; then
  gcloud secrets versions add gmail-token --data-file=token.json
else
  gcloud secrets create gmail-token --data-file=token.json
fi

if [ -n "$RESEND_API_KEY" ]; then
  if gcloud secrets describe resend-api-key --project=$PROJECT_ID &>/dev/null; then
    echo -n "$RESEND_API_KEY" | gcloud secrets versions add resend-api-key --data-file=-
  else
    echo -n "$RESEND_API_KEY" | gcloud secrets create resend-api-key --data-file=-
  fi
  gcloud secrets add-iam-policy-binding resend-api-key \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="roles/secretmanager.secretAccessor" \
    --quiet 2>/dev/null || true
  gcloud secrets add-iam-policy-binding resend-api-key \
    --member="serviceAccount:${COMPUTE_SA}" \
    --role="roles/secretmanager.secretAccessor" \
    --quiet 2>/dev/null || true
  RESEND_SECRETS=",RESEND_API_KEY=resend-api-key:latest"
  RESEND_ENV=",RESEND_FROM_EMAIL=drew@spycemedia.com"
  echo "Resend configured for higher sending limits."
else
  RESEND_SECRETS=""
  RESEND_ENV=""
fi

# 4. Create GCS bucket for daily forward limit state
BUCKET_NAME="receipt-forwarder-state-${PROJECT_ID}"
if ! gsutil ls -b "gs://${BUCKET_NAME}" &>/dev/null; then
  echo "Creating state bucket..."
  gsutil mb -l $REGION "gs://${BUCKET_NAME}" 2>/dev/null || true
fi
gsutil iam ch "serviceAccount:${COMPUTE_SA}:objectAdmin" "gs://${BUCKET_NAME}" 2>/dev/null || true

# 5. Grant secret access to service account
echo "Granting secret access..."
gcloud secrets add-iam-policy-binding openai-api-key \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor" \
  --quiet 2>/dev/null || true
gcloud secrets add-iam-policy-binding gmail-token \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor" \
  --quiet 2>/dev/null || true

# 6. Deploy function
echo "Deploying Cloud Function..."
gcloud functions deploy receipt_forwarder_http \
  --gen2 \
  --runtime=python311 \
  --region=$REGION \
  --source=. \
  --entry-point=http_receipt_forwarder \
  --trigger-http \
  --allow-unauthenticated \
  --timeout=300 \
  --set-env-vars "DEST_EMAIL=spyce@receipts.kick.co,MAX_FORWARDS_PER_DAY=1000,MESSAGES_PER_RUN=100,FORWARD_LIMIT_BUCKET=${BUCKET_NAME}${RESEND_ENV}" \
  --set-secrets "OPENAI_API_KEY=openai-api-key:latest,GMAIL_TOKEN_JSON=gmail-token:latest${RESEND_SECRETS}" \
  --quiet

# 7. Create scheduler job
echo "Creating Cloud Scheduler job..."
FUNCTION_URL=$(gcloud functions describe receipt_forwarder_http --gen2 --region=$REGION --format="value(serviceConfig.uri)")

if gcloud scheduler jobs describe receipt-forwarder-poll --location=$REGION &>/dev/null; then
  gcloud scheduler jobs update http receipt-forwarder-poll \
    --location=$REGION \
    --uri="$FUNCTION_URL" \
    --quiet
  echo "Scheduler job updated."
else
  gcloud scheduler jobs create http receipt-forwarder-poll \
    --location=$REGION \
    --schedule="*/10 * * * *" \
    --uri="$FUNCTION_URL" \
    --http-method=GET \
    --quiet
  echo "Scheduler job created."
fi

echo ""
echo "Deployment complete! The forwarder runs every 10 minutes."
echo "Function URL: $FUNCTION_URL"
