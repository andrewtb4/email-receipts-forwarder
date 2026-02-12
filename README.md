# AI Email Receipt Forwarder

Forwards only **receipts/invoices sent TO the company** (e.g., purchase confirmations, vendor invoices) to `spyce@receipts.kick.co`, while excluding emails where someone is asking the company FOR a receipt.

Uses OpenAI to classify each email before forwarding.

## Architecture

- **Gmail API**: Monitors inbox for new messages
- **OpenAI GPT-4o-mini**: Classifies emails as "receipt sent to us" vs "request for receipt"
- **Cloud Function**: Runs on Google Cloud (Pub/Sub or HTTP trigger)

## Setup

### Prerequisites

- Google Cloud project with billing enabled
- Gmail / Google Workspace account to monitor
- OpenAI API key

### 1. Enable APIs

```bash
gcloud services enable gmail.googleapis.com
gcloud services enable pubsub.googleapis.com
gcloud services enable cloudfunctions.googleapis.com
gcloud services enable storage.googleapis.com
```

### 2. Gmail OAuth credentials

1. Go to [Google Cloud Console](https://console.cloud.google.com/) → APIs & Services → Credentials
2. Create OAuth 2.0 Client ID (Desktop app)
3. Download JSON and save as `credentials.json` in the project root
4. Run a one-time auth flow to obtain `token.json`:

```bash
pip install -r requirements.txt
python -c "
from main import _get_gmail_service
_get_gmail_service()
# Opens browser for OAuth; token.json is created
"
```

### 3. OpenAI API key

Set `OPENAI_API_KEY` as an environment variable or in Secret Manager.

### 4. Configuration

| Variable | Description | Default |
|----------|-------------|---------|
| `DEST_EMAIL` | Forward destination | `spyce@receipts.kick.co` |
| `OPENAI_API_KEY` | OpenAI API key | (required) |
| `OPENAI_MODEL` | Model for classification | `gpt-4o-mini` |
| `HISTORY_STATE_BUCKET` | GCS bucket for Pub/Sub historyId | (required for Pub/Sub) |

## Deployment

See [DEPLOY.md](DEPLOY.md) for detailed deployment steps.

### Polling mode (simplest)

1. Deploy as an HTTP-triggered Cloud Function
2. Add Cloud Scheduler job to call the function every 5–15 minutes

### Pub/Sub mode (real-time)

1. Create Pub/Sub topic and grant Gmail publish permission
2. Set up Gmail watch to publish to the topic
3. Deploy as Pub/Sub-triggered Cloud Function
4. Create GCS bucket and prime `history_id.json` with the watch response

## Local testing

```bash
# Process recent messages (polling mode)
python main.py poll
```

Requires `credentials.json`, `token.json`, and `OPENAI_API_KEY` in the environment.

## Project structure

```
├── main.py          # Cloud Function entry, Gmail fetch, orchestration
├── classifier.py    # OpenAI classification logic
├── forwarder.py    # Gmail forward logic
├── config.py       # Configuration
├── requirements.txt
├── README.md
└── DEPLOY.md       # Deployment guide
```

## Cost estimate

- **Google Cloud**: Free tier covers most usage
- **OpenAI**: ~$0.01–0.02 per email (GPT-4o-mini)
- Example: 100 emails/day ≈ $1–2/month in AI usage
