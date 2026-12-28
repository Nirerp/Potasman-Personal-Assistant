# Private archive

The bot sends each generated PDF to the paired Telegram chat. Telegram stores its own copy. Financial reports use the existing reports prefix so portal downloads continue to work. General PDFs use documents/general/YYYY/MM. Both remain until you delete them, including while workloads are paused. Raw uploads still expire separately.

Use /documents to index legacy reports and show storage usage. Filter with /documents financial or /documents general. Use /document ID or /document YYYY-MM for one matching report. Choose a specific ID if several match. /delete_document ID requests a second confirmation within five minutes. Deleting a financial report removes its PDF, chart and report snapshot. Transactions and Telegram copies remain. /forget all affects conversation memory independently.

Archive buttons require message and callback_query in the Telegram webhook subscription. Keep the paired secret and private chat checks. After rollback, use commands if buttons are unavailable. Avoid dropping pending updates.

A delivery receipt prevents repeat uploads on acknowledged retries. A network interruption after Telegram accepts the file but before the receipt is recorded can still cause a duplicate on retry.
