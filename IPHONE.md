# Your first iPhone automation for Apple Pay

**Start with Part 1.** You can do it while the cloud is off. You need your iPhone with the Isracard Mastercard already in Apple Wallet. No bank login or card number goes into Shortcuts.

A shortcut is a list of steps called actions. An automation tells the phone when to run those steps. Here the trigger is a tap with one selected card. This won't capture every online purchase, standing order or purchase with a physical card.

## 1. Check what your card supplies, on the phone only

1. Swipe down in the middle of the Home Screen. Search for **Shortcuts** (קיצורי דרך). If missing, install Apple's Shortcuts app from the App Store.
2. Open **Automation** (אוטומציה) at the bottom. Tap **+** at the top right, or **New Automation** if the list is empty. Choose **Personal Automation** if asked.
3. Scroll to **Transaction** (עסקה). Under **When I Tap**, choose just the Isracard Mastercard. Leave merchant and category filters unrestricted. Choose **Run Immediately** if offered, then **Next**. Select **New Blank Automation** or **Create New Shortcut**. Labels vary by iOS version.
4. Tap **Search Actions**, type **Text**, then tap the Text action. This adds an editable box. Inside it type the word Merchant followed by a space.
5. With the cursor after the space, tap **Select Variable** above the keyboard, or press and hold the field and choose **Select Variable**. Pick **Shortcut Input**. Tap the inserted colored bubble, then choose **Merchant** or **Merchant Name**. A bubble is a value the phone fills in for each purchase. Typing the words “Shortcut Input” won't work.
6. On new lines repeat step 5 for **Amount** and **Currency** if available. Each time start with a fresh Shortcut Input bubble. If currency isn't separate, check whether Amount includes it. Look for a transaction date too.
7. Search for **Show Result** and add it below Text. Its input should be the Text action's output. Tap **Done** or the checkmark to save. There should be no URL, secret or network action yet.
8. At your next ordinary contactless Apple Pay purchase, unlock your phone and compare the result to the receipt. The play button alone has no Wallet transaction to pass in. Check the merchant, decimal amount and actual currency. The test does **not** record this purchase in the agent. It can be reconciled later from the statement.

**If something is missing**, stop here. Check the automation's selected card, then look at the Shortcut Input bubble again. If there is no Transaction trigger, check your iOS version under Settings → General → About. Make a note of the version and available field names. Don't share real payment details. No automatic upload is needed until we know which fields work. If currency is unavailable, a manual currency prompt is safer than assuming every transaction is ILS.

[Apple's guide to transaction triggers](https://support.apple.com/guide/shortcuts/apd65c67538a/ios) · [Example of selecting Wallet fields](https://expenses.cash/faq/import-transaction-from-wallet/)

## 2. Prepare an ILS purchase

Wait until the agent is back online before enabling uploads. Open Shortcuts → Automation → your card → the actions. Remove the temporary Show Result and Text actions using their × buttons. Add these actions in order. Use the variable picker to select earlier outputs when the suggested input is wrong.

1. **If** → choose the Shortcut Input currency property. For a three-letter currency code, set the condition to **is not** and enter **ILS**. Inside the If block add **Stop This Shortcut**. Leave Otherwise empty. Add all remaining steps below End If. If your phone uses a different format, adapt the comparison only after verifying it. Skip non-ILS purchases for now.
2. **Calculate** → choose Shortcut Input → Amount as the first value, multiplication (×) as the operator and 100 as the second value. Use a numeric amount in shekels. **Round Number** → round the calculation result normally to the ones place. ₪42.90 should become the integer 4290. Add **Set Variable**, name it Agorot and keep the rounded result as its value.
3. **Date** → Current Date, or use the transaction date if supplied with time. **Format Date** → choose ISO 8601 with time and time zone. If necessary use Custom with `yyyy-MM-dd'T'HH:mm:ssXXX`. Save the output with **Set Variable** as PurchaseTime.
4. For a unique event identifier, add another **Format Date**, select the original Date output, choose Custom and enter `yyyyMMddHHmmssSSS`. Add **Random Number** from 100000 to 999999. Add **Text** with the second formatted date bubble, a literal hyphen and the random number bubble. An example is `20261215141203015-738245`. Save this Text with **Set Variable** as EventID. Generate it once per purchase. A retry must reuse it.

## 3. Connect the phone to your agent

1. On your own trusted device open Secret Manager in your deployment project and select **device-auth** with your Google account. On the enabled version open the actions menu and choose **View secret value**. Copy the entire value privately. It starts with `Bearer `. Never paste it into chat, email or a shared shortcut. Anyone who can inspect the automation can see it.
2. Add **URL** and use the API origin from `terraform -chdir=terraform output -json urls`. Replace the host placeholder below and keep the path.

   `https://<YOUR-API-HOST>/v1/events/apple-pay`

3. Add **Get Contents of URL**. Make sure its input is the URL bubble. Expand the arrow or **Show More**. Change Method from GET to **POST**.
4. Under **Headers** tap **Add New Header**. In the key field type `Authorization`. In the value field paste the entire secret once, including its existing Bearer prefix. Keep it out of the URL.
5. Set **Request Body** to **JSON**. Tap **Add New Field** six times, choosing each type below. Use the exact keys in the left column. Select variables as bubbles except where the table says “type”.

| Key | Type | Value |
|---|---|---|
| event_id | Text | EventID |
| merchant | Text | Shortcut Input → Merchant |
| currency | Text | Type ILS only with the verified ILS guard above |
| amount_minor | Number | Agorot |
| occurred_at | Text | PurchaseTime |
| card_alias | Text | Type personal-mastercard |

6. Add **Show Result** for the output of Get Contents of URL. Save. At the next real tap, allow the connection only to your API host from Terraform output. Look for an id and a status such as pending. This means the agent accepted the purchase. Check the month-to-date report in the [portal](README.md#dashboard-and-operations) after processing. Telegram prompts require pairing and may wait until morning.
7. Once verified, remove the final Show Result. To stop tracking, open Automation → your card and select **Don't Run** or turn off **Enable This Automation**.

**Troubleshooting** — 403 usually means the secret or prefix is incorrect. For 422 check all six keys, integer amount and time zone. If offline or the agent is paused, uploads may be missed. Check the report before retrying. Running again with a new event ID could count the same purchase twice. Keep the monthly statement import for coverage.

[Apple's instructions for POST and JSON](https://support.apple.com/guide/shortcuts/apd58d46713f/ios)
