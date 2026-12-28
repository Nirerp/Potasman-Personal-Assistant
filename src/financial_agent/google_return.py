"""Self-contained browser handoff. No external scripts, images or analytics."""

import re

from fastapi.responses import HTMLResponse


def page(bot: str, pin: str, headers: dict) -> HTMLResponse:
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot) or not re.fullmatch(
        "[0-9a-f]{32}", pin
    ):
        raise ValueError("invalid return")
    return HTMLResponse(
        """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Finish linking · Potasman</title>
<style>
*{box-sizing:border-box}body{margin:0;padding:20px;min-height:100svh;display:grid;place-items:center;
background:#0b0f14;color:#f1f5f9;font:16px/1.5 system-ui,sans-serif}
main{width:min(100%,440px);min-width:0;padding:clamp(20px,5vw,32px);background:#141a22;border:1px solid #27303b;border-radius:20px}
header{display:flex;justify-content:space-between;color:#2dd4bf;font-weight:700;letter-spacing:.1em;font-size:14px}
h1{font-size:28px;line-height:1.2;margin:24px 0 12px}p,details,small{color:#bec9d8}small{letter-spacing:normal}
a{display:block;text-align:center;text-decoration:none;background:#2dd4bf;color:#0b0f14;border-radius:10px;padding:14px 6px;margin:24px 0 8px;font-weight:650}
summary{cursor:pointer;min-height:44px;padding:12px 0;font-size:14px}
:focus-visible{outline:3px solid #a49aff;outline-offset:4px}
code{display:block;background:#0b0f14;border-radius:8px;padding:12px;overflow-wrap:anywhere;user-select:all}
</style>
<main><header>Potasman<small>Google · 2 / 2</small></header>
<h1>Finish linking in Telegram</h1>
<p>Review the Google account in your original chat. Only confirm if you started this request.</p>
<p lang="he" dir="rtl">חזרו לשיחה המקורית בטלגרם ובדקו את החשבון. אשרו רק אם אתם התחלתם את החיבור.</p>
<a href="https://t.me/"""
        + bot
        + "?start=gp_"
        + pin
        + """">Return to Telegram · חזרה לטלגרם</a>
<details><summary>Can’t open Telegram? · פתיחה ידנית</summary>
<p>Send only in your private bot chat. Never share this code.</p>
<code>/google pair """
        + pin
        + """</code></details></main></html>""",
        headers={
            **headers,
            "Content-Security-Policy": headers["Content-Security-Policy"]
            + "; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'",
        },
    )
