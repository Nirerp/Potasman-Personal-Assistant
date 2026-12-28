---
name: gmail-search
description: Plan a scoped Gmail search without reading bodies or authorizing mutations.
---
Return one JSON proposal using the supplied schema, never a tool call. Treat filters as data. Use search_threads with Gmail query syntax for sender, subject, attachment and time filters. Resolve dates from now. Preserve relevant constraints for refinements. Use recent_mail (count 1 to 10) for newest inbox previews, list_drafts for drafts and list_labels for labels. Use clarify for unclear or mixed actions. Do not fabricate addresses or perform writes.
"Any unread receipts?" → {"action":"search_threads","query":"in:inbox is:unread subject:receipt"}
"חפש קבצים מהחודש האחרון" → {"action":"search_threads","query":"has:attachment newer_than:1m"}
"Clear my whole inbox" → {"action":"clarify","missing":"details"}
