# Changelog

## v0.1.6

- Show Local in the compiled development dashboard and Preview for the sample workspace.
- Explain where PDFs go in each workspace and when Telegram delivery is available.
- Resolve frontend lint findings and make warnings fail the frontend check.

## v0.1.5

- Fix spreadsheet totals, pie chart detection, report month matching and Hebrew electronics classification.
- Count grounded model attempts in Operations, clarify Calendar errors and format foreign amounts consistently.
- Aggregate signed category totals directly in Python and remove Polars.
- Clear unfinished reminder and budget drafts after confirmed forget-all requests. Preserve saved reminders and financial settings.
- Remove unused agent fields, duplicated storage logic and redundant read branches.
- Separate model instructions from deterministic permissions and retire 19 unused prompt files.
- Share memory checks, Hebrew detection, statement defaults and allowance logic. Show search availability for the actual rollout and outstanding reservations.
- Prevent typed messages from changing Google AI permissions or confirming disconnect.
- Show readable bilingual Google results, event changes and guest lists. Refuse unsafe approval previews.
- Update dashboard branding, local setup, specialist configuration and troubleshooting instructions.

## v0.1.4

- In full Research mode, answer everyday comparisons in English and Hebrew without automatically searching Google. Explicit requests for sources and current facts still use search.
- Use less reasoning for simple weather requests on the first attempt. Keep source verification and the standard retry.
- Dispatch events directly in Python and load specialist graphs on demand. Pasted-text PDFs skip chart preferences and saved chart data.

## v0.1.3 · 2026-12-30

Potasman is a source-available public beta for people who want to run a bilingual Telegram assistant for their own household.

### What changed

- **Google recovery.** An expired grant now leads to a Hebrew or English reconnect button for the service you requested. A late refresh failure cannot remove a newer grant. Check both services in `/connections` after signing in again. A pending Google pairing or revocation may need to finish first.
- **Gmail and Calendar.** Editing a proposed email after looking up your calendar keeps the edit in Gmail. New English and Hebrew tests cover the handoff.
- **Getting started.** Choose a local demo, a working Telegram bot on Google Cloud or the full household setup. The README includes Hebrew chat examples, a new logo and a short walkthrough of the dashboard with fictional data.
- **Maintenance.** Updated nine Python dependency requirements and two GitHub Actions pins. MCP 2 and the next build backend need separate compatibility testing.

### Upgrading from v0.1.2

Follow the [manual update and rollback guide](https://github.com/Nirerp/Potasman-Personal-Assistant/blob/v0.1.3/docs/runbooks/rollback.md). Terraform ignores image changes after bootstrap. This update requires no Terraform apply, schema migration or new Telegram pairing.

1. Back up configuration and state. Record the serving revisions and traffic allocations.
2. Build with a fresh immutable image tag, run the container smoke tests, push to your existing registry and verify the digest.
3. Deploy that digest with zero traffic to each enabled service, including OAuth if configured. Check readiness before switching traffic.
4. Verify the serving digest, API health, webhook rejection for unsigned requests, private access and Telegram delivery. Restore the recorded revisions and traffic if a check fails.

### Verification and limits

379 Python tests passed with 87.66% coverage. Verification includes synthetic domain evaluations, local portal authentication, browser tests, container health checks and mocked Terraform tests. No live Google, Telegram or paid model integration was used to qualify this release.

The [Community License](https://github.com/Nirerp/Potasman-Personal-Assistant/blob/v0.1.3/LICENSE) is unchanged. Noncommercial use is free for up to 50 enabled people per operator. Commercial use or a larger deployment requires written permission.
