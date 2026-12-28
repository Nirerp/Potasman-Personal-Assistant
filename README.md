# Potasman Personal Assistant

**A self-hosted Telegram assistant for your inbox, calendar and household spending.** Ask in English or Hebrew, get a morning agenda, turn a statement into a report, or pick up a search where you left off.

[![CI](https://github.com/Nirerp/Potasman-Personal-Assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Nirerp/Potasman-Personal-Assistant/actions/workflows/ci.yml)
[Quick start](#quick-start) · [Deploy on GCP](#deploy-on-google-cloud) · [Telegram](#pair-telegram) · [Google](#gmail-and-google-calendar) · [Privacy](#privacy-and-households) · [Contribute](CONTRIBUTING.md)

> **Source-available** under the [Community License](LICENSE). Noncommercial use is free for up to 50 enabled people per operator. Commercial use or larger deployments require prior written permission.

## See it in action

| Inbox, calendar and reminders | Spending and local research |
|:---:|:---:|
| ![Hebrew request to summarize an email, a delivery window, two calendar entries and a reminder](docs/images/mail.jpg) | ![Hebrew fuel spending and monthly report requests, followed by a children's show search and a change of city](docs/images/finance.jpg) |
| “Summarize my latest email” · “What’s on my calendar?” | “How much did I spend on fuel?” · “What about Ra’anana?” |

These are staged Telegram Saved Messages with fictional questions and replies. The [two-page Hebrew report](docs/images/sample-report.pdf) comes from the actual renderer using synthetic purchases and a refund.

![Operations dashboard preview with synthetic traffic, latency, costs and service health](docs/images/dashboard.png)

## What you can do

<img align="right" width="204" alt="Mobile spending dashboard showing synthetic expenses, refunds and installments" src="docs/images/spending.png">

- **Read and act on mail.** Ask “סכם לי את המייל האחרון”. Find messages, summarize them in another language and preview a reply. Google writes require a separate confirmation.
- **Plan your day.** Check availability, review conflicts and schedule events. Use `/briefing now` for today or opt into a daily or Sunday–Thursday morning agenda with `/briefing`.
- **Set reminders.** Try “תזכיר לי להתקשר לרופא בעוד שעתיים”. Times use Asia/Jerusalem. Requires household mode and [Workspace infrastructure](docs/deployment.md#7-google-workspace). Plain reminders need no linked account. Explicit reminders can arrive overnight.
- **Understand expenses.** Reconcile transactions, review unknown merchants, track installments and refunds, set spending limits and receive Hebrew PDFs. The ledger calculates totals in integer agorot.
- **Ask follow-ups.** Search public information with Google grounding. Change the city or date without repeating the question. Review citations before relying on current information.
- **Explore files.** Reply to a spreadsheet with “please analyze this”. Inspect summaries and charts before importing financial data.
- **Operate privately.** Track failures, latency, model usage and delivery. Each household member has a separate ledger, memory and Google connection.

<br clear="right">

## Quick start

**Start here without a Google account or bot token.** Use Linux or Ubuntu under WSL2. The lifecycle commands rely on Linux process ownership checks. On macOS use a Linux development environment for those commands, or run the frontend preview natively.

Install Git, Make, [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Node.js 22](https://nodejs.org/en/download) with npm. On Debian or Ubuntu install the rendering libraries and Hebrew fonts.

```bash
sudo apt-get update
sudo apt-get install -y git make curl libpango-1.0-0 libpangoft2-1.0-0 fonts-dejavu-core fonts-noto-core
git clone https://github.com/Nirerp/Potasman-Personal-Assistant.git
cd Potasman-Personal-Assistant
uv python install 3.13
uv sync --frozen
make dev
```

Open [localhost:8080](http://127.0.0.1:8080). Sign in as **owner** using the generated password in `.data/lifecycle/dev-password`. View it only on your own device. A healthy server returns HTTP 200 from `curl -fsS http://127.0.0.1:8080/health`. Stop with `make local-stop`. SQLite and local files persist in `.data/`. The sandbox disables AI and disconnects Telegram and cloud storage.

**Try the dashboard with built-in examples** in a separate terminal. No uploads, credentials or database seeding required.

```bash
cd frontend
npm ci
npm run dev
```

Visit [the synthetic preview](http://127.0.0.1:5173), select **Spending** or click an operation to inspect its trace. Stop with Ctrl+C. This preview runs independently of the local portal. To serve the compiled dashboard from the Python app, run the following from the repository root, then restart the sandbox.

```bash
(cd frontend && npm run build)
mkdir -p src/financial_agent/nexus
cp -R frontend/dist/. src/financial_agent/nexus/
```

## How it works

```mermaid
flowchart LR
    TG[Telegram] --> API[Webhook API]
    Pay[iPhone Shortcut] --> API
    API --> Tasks[Cloud Tasks] --> Worker
    Tick[Cloud Scheduler] --> Worker
    Worker --> Domains[Gmail · Calendar · Finance · Research]
    Worker --> DB[(Firestore)]
    Worker --> Files[(Private Storage)]
    Worker --> TG
    Domains --> Google[Delegated Google tools]
    Domains --> AI[LiteLLM · Vertex AI · Search]
    Browser --> IAP[Owner sign-in] --> Portal[Dashboard]
    Portal --> DB
    Portal --> Files
    Portal --> Ops[Logging · Trace · Monitoring]
    Browser --> OAuth[Optional OAuth callback] --> DB
```

One container image serves separate API, worker, portal and optional OAuth roles. Python routes requests to deterministic tools or in-process LangGraph specialists. A shared executor checks permissions and pending approvals. Chat, financial arithmetic, document rendering and scheduled delivery do not require separate agent servers. Read the [architecture](docs/architecture.md) and [prompt provenance](docs/skill-sources.md).

### Why Google Cloud and Cloud Run?

A household bot often gets a burst of messages, then sits idle. Cloud Run can scale to zero between requests. Tasks handle durable work, Scheduler wakes the worker and managed identities connect to storage and Vertex AI without distributing service account keys.

| Tradeoff | Cloud Run in this project | Always-on VPS or VM |
|---|---|---|
| Idle time | No configured minimum instances | Pay for provisioned time |
| First message | Cold starts can add seconds | Warm process if kept running |
| Maintenance | Managed host and revisions | You manage patching, workers and restarts |
| Best fit | Intermittent webhooks and queued tasks | Sustained load or low-latency persistent connections |

A VPS can be economical with steady traffic. Porting this deployment also requires replacements for the managed queue, identity, scheduling and storage integrations.

**Cost planning.** For light use, start with a $10 monthly alert in a USD billing account, then measure actual spending. This is a planning example, not a guaranteed bill. The shared application allowance checks 400 model attempts, $3.95 estimated AI usage and 300 search units per Jerusalem month. Billing alerts do not stop spending. Images, storage, secrets, keys, logging and network usage can cost money even when compute is paused. Review [Cloud Run pricing](https://cloud.google.com/run/pricing), [Vertex AI pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing) and your billing account’s remaining free usage.

## Deploy on Google Cloud

The [step-by-step deployment guide](docs/deployment.md) includes copyable commands, configuration, checks and recovery. Follow it in order. The public template has been validated offline with mock plans. A new billable project has not been deployed for this release.

1. [Create a dedicated project](docs/deployment.md#1-project-and-tools), link billing, authenticate the CLI and enable APIs.
2. [Configure Terraform](docs/deployment.md#2-configuration) using the example below. Replace every placeholder with your own settings. Keep the same project and region throughout.
3. [Bootstrap the registry](docs/deployment.md#3-registry-and-image), push your Linux image and create the device secret.
4. [Deploy and check access](docs/deployment.md#4-core-services). Keep the worker and portal private. Pair Telegram before enabling household features.
5. [Configure browser sign-in](docs/deployment.md#6-private-dashboard) and optionally [Workspace](docs/deployment.md#7-google-workspace).

```bash
cp .env.example .env
cp terraform/terraform.tfvars.example terraform/terraform.tfvars
# Edit both files privately before continuing.
. ./.env
```

### Pair Telegram

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`, choose a display name and a unique username ending in `bot`. Keep the token private. Use a fresh bot without a webhook.
2. From the deployed checkout run `bash scripts/pair-telegram.sh --check`, then `bash scripts/pair-telegram.sh`. Enter the token at the hidden prompt.
3. Send the displayed one-time `/start` command in a **private chat** with your bot. Return to the terminal, review the Terraform changes and accept only the expected pairing.
4. Send `/start` again and check the menu. Ask “What can you do?” and verify delivery. The [pairing guide](docs/deployment.md#5-telegram) explains secrets, webhooks and recovery. Telegram’s Bot API is sufficient.

### Gmail and Google Calendar

Configure a **separate OAuth client** for delegated Google access using [these instructions](docs/deployment.md#7-google-workspace). Each eligible person sends `/connect`, selects Gmail or Calendar and opens the sign-in button in their external browser. Return to the same Telegram chat to finish. Enable AI only if you want private content processed by Vertex AI for requested tasks. Test a read before previewing any change. Use `/connections` to review or disconnect.

### AI and agent settings

The worker uses LiteLLM with `vertex_ai/gemini-3.5-flash-lite` by default. Confirm model availability for your project. Private Google processing stays on Vertex and grounded search requires a compatible Google model. For other roles, configure a compatible model and its provider credentials on the worker only. See [configuration and switches](docs/deployment.md#8-configuration-reference).

### Apple Pay and statements

Follow the [iPhone Shortcut walkthrough](IPHONE.md) for a Wallet transaction trigger. Use the API URL from your own Terraform outputs. Apple Pay provides provisional observations. Physical-card, online and recurring charges may be missing. This app does not log into your bank.

For Israeli ILS accounts, export a complete Isracard or Bank Leumi statement. Prefer CSV or Excel. PDF layout support varies. Reply to the file with `/analyze isracard 2026-11` or `/analyze leumi 2026-11` using the actual billing month. Resolve warnings, compare totals and only then use `/import isracard 2026-11` or the Leumi equivalent. Direct import commands can save records. Check **Statements** for coverage and use `/report 2026-11-01 2026-11-30` for a date range. Other providers need their own parser and tests.

**If a statement conflicts**, check the provider, account and billing month. Reimporting the same transactions keeps a single copy. A different statement for that same account, provider and month is blocked to protect the existing ledger. Check the original export before trying again.

## Privacy and households

**The operator can inspect recorded household conversations, including financial messages.** Explain this before inviting anyone. Private Google turns expose operational metadata in the dashboard. Telegram retains its own copies. Administrators of the cloud infrastructure remain trusted. Never send passwords or recovery codes.

- Enable household mode only after verifying owner pairing and storage retention. Send `/invite`, share the single-use link privately, confirm the claimant and obtain consent. Members select providers in Settings.
- `/memory off` stops personalization. For members, `/privacy withdraw` suspends access and purges shared history. Owner `/remove` revokes access. Account deletion requires separate confirmation.
- Raw uploads expire after seven days and recorded conversations after 90 days. Generated reports remain until deleted. Full Research filters expire after 24 hours. Only confirm a saved city if you want it remembered.
- Use only public business names for merchant research. The assistant can ask you to classify unresolved purchases. Review every proposed financial change.

## Dashboard and operations

| Command | What happens |
|---|---|
| `make dev` / `make local-stop` | Start the local sandbox or stop managed local processes |
| `make status` | Inspect local processes, service scaling, queue and scheduler |
| `make start` | Resume cloud workloads and open a proxy when needed |
| `make dashboard` | Open the protected portal or IAM proxy |
| `make stop` | Pause the assistant and stop local processes, keeping the cloud dashboard available |
| `make stop-all` | Also pause the cloud portal. Persistent resources remain |
| `make test` / `make eval` | Run synthetic regression tests or offline domain evaluations |

Source your operator environment before cloud commands. While paused, new purchases, messages and scheduled deliveries may be missed or delayed. See [diagnostics](docs/diagnostics.md), [troubleshooting](docs/deployment.md#9-troubleshooting) and [rollback and cleanup](docs/runbooks/rollback.md).

## Roadmap

Planned work includes WhatsApp, weekly meeting briefings, a dedicated Conversation specialist, coordination across domains, subscription monitoring and proactive spending insights. Further integrations under consideration include Drive, Docs, Sheets, Photos and additional financial providers. Search latency and cold starts remain performance priorities.

## Contributing and permission

Fork → branch → pull request → automated checks → maintainer review. **Only Nirerp merges accepted changes.** Read [Contributing](CONTRIBUTING.md), [developer checks](docs/ci.md) and [Security](SECURITY.md).

The [Community License](LICENSE) counts distinct enabled people across deployments under common control. [Request written permission](https://github.com/Nirerp/Potasman-Personal-Assistant/issues/new/choose) before any commercial use or enabling a 51st person. No license telemetry is required.

See [third-party notices](THIRD_PARTY.md) for the sample report fonts and dependency information.
