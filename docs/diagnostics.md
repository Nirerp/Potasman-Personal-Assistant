# Incident diagnosis

Use a trusted local checkout with Application Default Credentials scoped to this project, Logs Viewer and Cloud Trace User. Runtime service identities do not need these read roles. Do not paste logs, raw API responses or Telegram content into issues.

```sh
make diagnose
make diagnose AT="2026-12-16 14:32"
make diagnose SINCE=2h JSON=1
make errors SINCE=1d
make traces
make diagnose TRACE=0123456789abcdef0123456789abcdef
```

Replace the sample trace ID. The default window is 30 minutes. AT accepts Jerusalem local time or ISO time with an offset. Time lookup expands from two minutes either side to ten for Telegram, then includes later events for up to ten candidate operations. Compare routes and delivery stages before drawing conclusions. Rejected HTTP requests do not export spans. Each query checks up to six 500-entry pages and retrieves up to five traces. Narrow partial results by time or trace. No matches can mean retention expiry, disabled logging, ingestion delay, a paused workload or an upstream failure. Check make status and the latest Production run.

Use the diagnose-incident development skill for read-only investigations. Start with the failure closest to its source and check later attempts for recovery. The worker can acknowledge an event that needs review. Context includes the revision, safe application location and fingerprint when available. Model calls can fall back without throwing. Telemetry alone cannot explain semantic mistakes. Telegram remains unchanged.

Rejected Telegram requests, including deployment probes, remain visible as HTTP events but never count as matching chat operations.

Public web queries use up to 2,048 output tokens per attempt. Empty, truncated or unverifiable responses get one focused retry within existing limits. Merchant research keeps its own category parser. Diagnostics distinguish failed evidence checks from service and budget errors.

Worker outcomes distinguish degraded answers from successful delivery, and successful retries count as recovered. These labels are included in log filters. The overview includes recovered turns in the success rate and degraded turns in the failure series.
