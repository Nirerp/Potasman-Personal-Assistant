# Architecture

The public FastAPI service validates device events and the Telegram webhook. The private portal handles statements and report downloads. Firestore records pending events. Cloud Tasks serializes delivery to the private worker. Cloud Scheduler retries abandoned work and triggers scheduled reporting.

LangGraph routes purchases, chat, attachments, statements and reports. The ledger handles classification, budgets, refunds and reconciliation. Temporary previews use isolated SQLite storage. Durable statements and reports use Firestore and private Cloud Storage. Pillow renders bidirectional charts and WeasyPrint generates PDFs. LiteLLM mediates optional model access. Google lookup accepts public questions and approved public business names. Only the current filtered public question and explicit topic follow-ups go to search. SEARCH_SUGGESTIONS_REQUIRED=1 uses the authenticated results page. Views expire after 24 hours and legacy topics after 30 days. New Research filters expire after 24 hours. No bank login or general shell tool is available to the assistant.

The core services and optional OAuth callback share one image and dispatch by ROLE. A release must preserve the existing identities, service configuration and queue compatibility. Keep changes compatible with both the current and previous revision during rollout.

Runtime skill prompts load on demand. Python controls the tool allowlist and request budgets.

Free text uses bilingual chat. Inspect /memory, use /remember TEXT or /forget ID, /forget all then /forget confirm, /memory off or /memory on. Working context expires after a day. General preferences and summaries persist until erased. Deletion leaves the ledger, documents and Telegram copies intact.

Intent routing classifies read-only requests in the worker. The model only receives filtered ambiguous questions. File identifiers, worksheet contents and commands are excluded from classification. A model result never authorizes an import.

Ask what the assistant can do, or use /help or /capabilities. The bilingual catalog is rendered locally from enabled skills and usage limits. A question about weather support requires no live lookup.

Reply to a statement or add a caption like “please analyze this” or “נתח את הקובץ”. One unambiguous recent upload can be selected for 15 minutes. /memory off requires a direct reply or caption. A preview never imports transactions.

General CSV, XLS and XLSX analysis uses the first populated row as headers. Choose a worksheet by name or number. Ask for an average by column, a comparison by quarter, a top ranking or a filter such as filter Region = North. Tables remain local to the worker and are downloaded again for each query. Files support up to 12 sheets, 100 columns and 200,000 cells in total, with up to 10,000 data rows per sheet. Capped chart output is labeled.

For natural-language imports, request “save these transactions” and supply one provider and billing month such as Isracard 2026-01. Inspect the preview and confirm within five minutes. This requires a complete readable ILS statement and rechecks the downloaded file. Unverified control totals remain unverified. The original /import command still performs its explicit direct import.

For capability checks, use /help or ask in English or Hebrew. Weather and events use search when available. An inquiry about supported features stays local. After an upload, ask for a preview, then a column average or a chart. Use a direct reply if several files are recent. Optional follow-up metadata expires with the original selection and is cleared by /forget all.

Production emits financial.v1 JSON on stdout. A random operation ID links submission and processing. Use stage, outcome, HTTP status, retry count and safe error fingerprints for diagnosis. Never interpolate request values or exception text. LOG_LEVEL defaults to INFO.

Cloud Run exports manual OpenTelemetry spans to Cloud Trace with its service identity. TRACING_ENABLED defaults to 1 in Cloud Run and 0 locally. TRACE_SAMPLE_RATE defaults to 1 and TRACE_TIMEOUT_SECONDS to 2 (maximum 3). Load the trace SDK before accepting requests so the first export has its full network deadline. HTTP 4xx responses retain safe logs without span export. Only the private worker accepts traceparent on /work. Pending events retain the original traceparent for recovery, older events start a fresh trace. Export is bounded to 200 spans per request. No payload capture, baggage or automatic HTTP instrumentation.

Skills, routing, model usage, budget crossings, grounding, storage, rendering and delivery use the same closed schema. Model costs are estimates in micro-USD using the existing usage counter and fallback. Unknown model IDs are grouped as other. Scheduler checks pending work every 15 minutes and records stalls at 15 minutes. Ordinary clarification and rate-limited API attempts have distinct outcomes.

## Dashboard

Only the authenticated portal exposes /v1/dashboard. Browser filters run against a bounded, cached projection shared with the diagnostic CLI. Six pages of 500 log entries at most are queried for each fixed lookback. The partial flag marks truncation. Worker outcomes use the latest attempt per operation. Dashboard reads are excluded from application telemetry. Infrastructure uses service, scheduler and queue state plus the Cloud Monitoring depth sample.

Trace drill-down verifies the trace against assistant logs first. Incident counts group failure events by stage, safe fingerprint, code and status. AI counters cover the selected log window, while the allowance comes from the current Jerusalem billing month. Partial log windows are labeled.

## Conversation history

Capture starts at worker execution for new turns. The owner-only history index contains timing, hashed message references, trace linkage, safe tool labels and outcomes. The private bucket holds sanitized conversation text and projected step details for 90 days. Reply references take precedence over the 30-minute grouping interval. Recovered attempts share a turn. The worker stores delivered text before ephemeral Telegram cleanup and records only the permitted chat display of grounded answers. No provider envelopes, attachment bodies or hidden reasoning are copied. Each projected input or output is limited to 64 KiB. Diagnostics and Cloud Trace retain only operational metadata. Capture failures skip history without retrying a delivery.

Use Settings to pause history or delete a conversation. For the owner, /memory off suspends capture and confirmed /forget all erases history too. These controls leave Telegram copies, financial records and PDF archives intact. Application reads exclude expired turns immediately and the maintenance job purges stale indexes daily. History is for owner inspection and is never used for model prompts. Redaction is heuristic. Never send credentials in chat.

## Household rollout

Family access defaults off. The configured private owner chat retains the existing `personal` namespace. The server-only household registry stores opaque member IDs and hashed 24-hour invites. A claimed invitation alone grants no assistant access.

Member stores share cloud clients but scope each database and file operation to the authenticated workspace. New chat clears temporary references, confirmation and turn state. Explicit replies cannot rejoin an earlier session in history.

Only trusted tasks can select a workspace. Unscoped legacy tasks resolve to the owner. Workers check the stored event identity and session, then revalidate recipients before sending text, photos or PDFs.

In family mode the owner uses /invite, shares a private deep link and verifies the claimant before approval. /members lists pending requests and /revoke_invite revokes all unused links. Language selection, owner approval and explicit versioned consent precede access. Account controls bypass model calls and transcript recording.

Use /start to refresh the private Telegram command menu. /settings includes language, preferred name, provider selection, notifications, monthly reports and memory. /new clears temporary context. For members, personalization and consented recording are separate. The owner keeps the original history controls.

The server registry lives in the owner workspace at `system/household`. Only the configured owner chat can administer invitations. Transactions bind one claimant per invite. Jobs carry an opaque member ID and event reference. The stored authorization epoch prevents replay across suspension and reactivation. Chat and attachment work also checks the session generation. The single worker handles lifecycle operations and user work serially. Revisit write fencing before increasing concurrency.

Firestore separates `users/{uid}` workspaces. Member files use `members/{raw,conversations,reports,documents}/{uid}/`. Match the owner’s seven-day raw and 90-day transcript lifetimes. Suspension hides transcripts before cleanup, discards pending work and temporary summaries, and retains ledger data, PDFs and explicit preferences. The scheduler retries partial cleanup. Confirmed account deletion also removes bindings, files and individual usage attribution. Aggregate spending limits remain intact. No cleanup runs while paused.

The portal checks owner authentication for every request. The selected member is a POST field for history queries only. Read the registry before and after constructing a member result. Browser state is kept in memory. Never pass selected member IDs into spending endpoints. The directory displays monthly estimates from the shared atomic usage document. Calls reserve one cent before execution, corrected for reported cost. A terminated request may leave a reservation charged.

## Private Google connections

GOOGLE_ROLLOUT defaults off. The owner pilot and family release require a separate agent OAuth web client. Ask to connect in English or Hebrew, use Settings or send /connect. Open the single-use link in an external browser. Return to the original private chat via a one-time Telegram deep link or the manual pairing command. The webhook reserves /start gp_ before household invitations. Both return paths redeem the same private proof. An interrupted request stays encrypted, bound to the user, session and grant version. Only Continue resumes it within 15 minutes. Review the account before confirming. /connections shows grants and optional Vertex processing. /disconnect locks access locally and queues failed revocations for retry.

The OAuth role serves only health, connect and callback. OAuth state, nonce, secure browser cookie, PKCE and the active membership version bind the exchange. Encrypted grants use per-record AES-GCM keys wrapped with Cloud KMS and workspace-specific authenticated data. Never expose credentials to the dashboard. The API can encrypt queued inputs but cannot decrypt. Private Google events bypass ordinary transcript capture and memory. Use /google before entering sensitive information. Detection in general chat is heuristic. /google exit or /new clears temporary context. Telegram retains copies.

Removal invalidates invitations issued before the removal timestamp for that returning account. Private events carry the connection version inside the encrypted body. Recheck it on execution so queued requests cannot run on a newly linked account. Failed revocations must not block unrelated ledger maintenance. Never revoke a pending grant that belongs to a different active household identity.

## Scheduled Telegram work

Private reminder commands enter before chat and Google transcript routing. The API seals the input and submits a private event. The worker stores user-scoped encrypted timer text. Each scheduled Cloud Task addresses only a user, opaque timer ID and version on the authenticated worker. Membership epochs invalidate revoked timers. Future timers are separate from pending chat events. Delivery claims protect against concurrent dispatch. Ambiguous delivery goes to review instead of blind resending.

The existing quarter-hour tick schedules upcoming work inside a rolling 28-day window, recovers overdue timers and advances stale briefings. Daily and weekly series use Jerusalem wall time. The same queue and lifecycle commands cover both features. Reminder scheduling needs household mode and the configured KMS key on API and worker even for users without Google connections. Calendar briefings require explicit owner consent and an active matching Calendar grant.

### Google conversation routing

The private entry check in `google_intent.py` runs before transcript capture. Explicit Google mode and recent Google turns also route follow-ups privately. In `google_chat.py`, the post-link choice is scoped to one connection version and expires in five minutes. Adding a service for the same account preserves that choice. Disconnecting removes it.

In `workspace.py`, common reads run locally without model access. With consent, other Google requests go to the existing Vertex AI planner as typed proposals. Its 15-minute encrypted session holds result references, the previous read filters, and an incomplete request when clarification is needed. Search results are not passed to intent planning. The worker validates proposals and handles confirmations separately. Missing events in a complete response with Calendar time zone metadata represent an empty list. Pagination and malformed payloads still warrant warnings.

Calendar uses a private projection of event references, previous Calendar filters and edit fields. Its registry allows three reads and four proposal types. The shared calendar engine operates on Jerusalem wall times and exclusive ends. Partial or unexpanded pages cannot establish free time. Registration alone does not activate routing.

Full Calendar mode prepares proposals only. Editing binds the original action, reference and digest. Conflict choices use a private five-minute nonce. Picking a slot or keeping an overlap only opens a preview. The shared executor checks the event and busy window again, then claims the approval once before calling Google. A changed calendar invalidates approval. Series edits and unverified occurrence identifiers are refused. Email-to-event extraction stays in Workspace and submits only proposed event fields to full Calendar mode.

### Public Research release boundary

Use the authenticated household scope throughout research. In single and full mode a cached, checkpoint-free graph verifies the session at execution and after each model response. The owner selects the audience. Full mode stores only public filters for 24 hours, with a separately confirmed city preference. Legacy retains its earlier topic format. The owner-only suggestion view is used only when required for the owner. Members never receive a portal link. Projected research turns and city callbacks contain operational metadata only. Never move grounded replies into the ledger, personalization, PDF generation or evaluation data.

For subagent searches the household reserves $0.01 for tokens plus three queries at the paid estimate of $0.014 each before each attempt. It reconciles reported query counts and conservatively retains the estimated cost on missing metadata. A crashed reservation remains charged. This estimate may overstate cost when free queries remain and may understate it when a request produces more queries. It is not a Google billing cap. The global call and tool limits remain shared with the other agents.
