import csv
import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import partial

from . import observe
from .ledger import active, ingest, norm
from .store import key

DEFAULT_ALIAS = "personal-mastercard"
PROVIDERS = {"ישראכרט": "isracard", "לאומי": "leumi"}


class StatementError(ValueError):
    """Only safe, non-sensitive messages intended for the user."""


def clean(v):
    return re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", str(v)).strip()


def heading(value):
    name = norm(clean(value or ""))
    name = re.sub(r" (?:ב?ש ח|ב?שח|ils|nis)$", "", name)
    return {
        "תאריך ביצוע העסקה": "תאריך עסקה",
        "תאריך ביצוע עסקה": "תאריך עסקה",
        "מועד העסקה": "תאריך עסקה",
        "מועד עסקה": "תאריך עסקה",
        "תאריך הפעולה": "תאריך פעולה",
        "תאריך רכישה": "תאריך עסקה",
        "תאריך הרכישה": "תאריך עסקה",
        "תאריך ושעת העסקה": "תאריך עסקה",
        "transaction date": "date",
        "purchase date": "date",
        "שם העסק": "merchant",
        "שם בית העסק בארץ": "merchant",
        "שם בית עסק בארץ": "merchant",
        "שם ביתעסק": "merchant",
        "שם בית המסחר": "merchant",
        "merchant name": "merchant",
        "תאור": "תיאור",
        "תאור הפעולה": "תיאור",
        "תיאור פעולה": "תיאור",
        "תאור פעולה": "תיאור",
        "פרטי הפעולה": "תיאור",
        "סכום החיוב": "סכום לחיוב",
        "סכום החיוב בחשבון": "סכום לחיוב",
        "סכום העסקה": "סכום עסקה",
        "סכום לחיוב בחשבון": "סכום לחיוב",
        "סכום חיוב בחשבון": "סכום לחיוב",
        "סכום מקורי": "original",
        "סכום חובה": "חובה",
        "סכום זכות": "זכות",
        "תאריך החיוב": "תאריך חיוב",
        "מועד החיוב": "תאריך חיוב",
        "מטבע החיוב": "מטבע חיוב",
        "מטבע לחיוב": "מטבע חיוב",
        "billing date": "billing",
        "billing amount": "סכום לחיוב",
    }.get(name, name)


DATES = ("date", "תאריך עסקה", "תאריך העסקה", "תאריך פעולה", "תאריך")
MERCHANTS = (
    "merchant",
    "שם בית עסק",
    "שם בית העסק",
    "בית עסק",
    "תיאור",
    "תיאור הפעולה",
    "פעולה",
    "description",
)
AMOUNTS = ("סכום לחיוב", "סכום חיוב", "amount", "סכום", "סכום עסקה")


def tables(data, ext, names=None):
    if names is None:
        names = []
    f = io.BytesIO(data)
    if ext == "csv":
        try:
            s = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            s = data.decode("cp1255")
        names.append("CSV")
        yield csv.reader(io.StringIO(s), delimiter=max(",;\t", key=s.count))
    elif ext == "xlsx":
        import openpyxl

        if not zipfile.is_zipfile(f):
            raise StatementError(
                "הקובץ אינו חוברת XLSX פתוחה. בדקו אם הוא מוגן בסיסמה או נשמר בפורמט אחר."
            )
        with zipfile.ZipFile(f) as archive:
            if sum(x.file_size for x in archive.infolist()) > 50000000:
                raise StatementError("חוברת Excel גדולה מדי לאחר פתיחה.")
        book = openpyxl.load_workbook(
            f, read_only=True, data_only=True, keep_links=False
        )
        try:
            for sheet in book.worksheets:
                names.append(sheet.title)
                sheet.reset_dimensions()
                yield sheet.values
        finally:
            book.close()
    elif ext == "xls":
        import xlrd

        b = xlrd.open_workbook(file_contents=data)
        for s in b.sheets():
            names.append(s.name)
            if s.nrows * s.ncols > 200000:
                raise StatementError("יש לייצא טבלה קטנה יותר")
            yield [
                [
                    xlrd.xldate_as_datetime(c.value, b.datemode)
                    if c.ctype == 3
                    else c.value
                    for c in s.row(i)
                ]
                for i in range(s.nrows)
            ]
    elif ext == "pdf":
        import pdfplumber

        with pdfplumber.open(f) as pdf:
            for p in pdf.pages:
                yield from p.extract_tables()
    else:
        raise ValueError


def minor(v):
    s = re.sub(r"[,₪\s]", "", clean(v)).replace("−", "-")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    if s.endswith("-"):
        s = "-" + s[:-1]
    n = Decimal(s) * 100
    if not n.is_finite() or n != int(n) or abs(n) > 10**12:
        raise ValueError
    return int(n)


def day(v):
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    for fmt in (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d/%m/%y",
        "%d.%m.%Y",
        "%d-%m-%Y",
        "%d.%m.%y",
        "%d-%m-%y",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
    ):
        try:
            return datetime.strptime(clean(v), fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError


_TOTAL = re.compile(r"^(?:סה כ|סהכ|סך הכל|סך הכול|total|subtotal)(?: |$)")


def _cell(cells, columns, *keys):
    for name in keys:
        index = columns.get(name)
        if index is not None and index < len(cells):
            value = cells[index]
            if value is not None and str(value).strip():
                return value
    return None


def _transaction(get, where, raw_date, provider, period, alias, preview):
    raw_billing = get("billing", "תאריך חיוב", "מועד חיוב")
    fallback = False
    try:
        billing = day(raw_billing) if raw_billing is not None else None
    except ValueError:
        raise StatementError(where + " · תאריך החיוב אינו תקין.") from None
    try:
        d = day(raw_date)
    except ValueError:
        if not preview or not billing:
            raise StatementError(where + " · תאריך העסקה חסר או לא זוהה.") from None
        d = billing
        fallback = True
    if billing is None:
        billing = period + "-01" if provider == "isracard" and d[:7] != period else d
    merchant = str(get(*MERCHANTS) or "").strip()
    if not merchant or len(merchant) > 160:
        raise StatementError(where + " · שם בית העסק חסר או ארוך מדי.")
    if provider != "preview" and billing[:7] != period:
        raise StatementError(
            where
            + " · התאריך מחוץ לחודש שנבחר. לתצוגה של כל החודשים השיבו עם /analyze."
        )
    credit = get("זכות", "credit")
    debit = get("חובה", "debit")

    def amount(v):
        try:
            return minor(v)
        except (InvalidOperation, ValueError, OverflowError):
            raise StatementError(
                where + " · סכום חסר או לא מספרי. בדקו גם נוסחאות ללא ערך שמור."
            ) from None

    amt = (
        amount(debit or 0) - amount(credit or 0)
        if debit is not None or credit is not None
        else amount(get(*AMOUNTS))
    )
    kind = "expense"
    if provider == "leumi" or (
        provider == "preview" and (credit is not None or debit is not None)
    ):
        if get("kind") == "transfer":
            kind = "transfer"
        elif re.search("ישראכרט|isracard", merchant, re.IGNORECASE):
            kind = "settlement"
        elif amt < 0:
            kind = "income"
    currency = clean(get("currency", "מטבע חיוב") or "ILS").upper()
    if currency in {"₪", 'ש"ח', "ש״ח", "שח", "NIS"}:
        currency = "ILS"
    row = dict(
        date=d,
        billing=billing,
        amount=amt,
        merchant=merchant,
        currency=currency,
        kind=kind,
        source=provider,
        card_alias=alias,
    )
    original = get("original", "סכום עסקה")
    sector = get(
        "קטגוריה",
        "ענף",
        "ענף בית העסק",
        "ענף בית עסק",
        "תחום פעילות",
        "סוג בית עסק",
        "סוג בית העסק",
        "סיווג",
        "קטגוריית הוצאה",
        "category",
        "sector",
        "merchant category",
    )
    if sector:
        row["sector"] = clean(sector)[:100]
    if original:
        row["original"] = amount(original)
    m = re.search(
        r"(\d+)\s*(?:/|מתוך|-מ)\s*(\d+)",
        str(get("installment", "תשלומים", "פרטים", "פירוט נוסף") or ""),
    )
    if m:
        i, n = map(int, m.groups())
        if not 1 <= i <= n:
            raise StatementError(where + " · פרטי תשלומים לא תקינים.")
        row.update(
            installment_index=i,
            installment_count=n,
            plan=key(alias, d, merchant, n, amt),
            remaining=(n - i) * amt,
        )
    return row, fallback


@observe.measured("statement.parse", "SPREADSHEET_PARSE_FAILED")
def parse(data, ext, provider, period, alias, *, issues=None):
    """Strict by default. Preview callers collect (included, safe explanation) for each affected row."""
    rows = []
    found_header = False
    for sheet_no, table in enumerate(tables(data, ext), 1):
        cols = {}
        for line, cells in enumerate(table, 1):
            where = f"טבלה {sheet_no}, שורה {line}"
            names = [heading(x) for x in cells]
            if not any(names):
                continue
            if any(x in names for x in DATES) and any(
                x in names
                for x in MERCHANTS + AMOUNTS + ("חובה", "זכות", "credit", "debit")
            ):
                cols = {n: i for i, n in enumerate(names)}
                if not any(x in cols for x in MERCHANTS):
                    raise StatementError(
                        where + " · חסרה עמודת שם בית עסק או תיאור פעולה."
                    )
                if not any(
                    x in cols for x in AMOUNTS + ("חובה", "זכות", "credit", "debit")
                ):
                    raise StatementError(
                        where + " · חסרה עמודת סכום לחיוב או חובה וזכות."
                    )
                found_header = True
                continue
            if not cols:
                continue

            get = partial(_cell, cells, cols)
            raw_date = get(*DATES)
            if any(_TOTAL.match(n) for n in names) and (
                raw_date is None or _TOTAL.match(heading(raw_date))
            ):
                continue
            try:
                row, fallback = _transaction(
                    get, where, raw_date, provider, period, alias, issues is not None
                )
            except StatementError as exc:
                if issues is None:
                    raise
                issues.append((False, str(exc)))
                continue
            if fallback:
                issues.append(
                    (True, where + " · נעשה שימוש בתאריך החיוב במקום תאריך העסקה.")
                )
            rows.append(row)
            if len(rows) > 490:
                raise StatementError(
                    "יש יותר מ־490 תנועות. יש לייצא חודש אחד בכל קובץ."
                )
    if not found_header:
        raise StatementError(
            "לא זיהיתי שורת כותרות עם תאריך, בית עסק או תיאור וסכום. אפשר לשתף רק את שמות העמודות לצורך התאמה."
        )
    if not rows and not issues:
        raise StatementError("זיהיתי כותרות אך לא מצאתי תנועות.")
    return rows


class StatementConflict(ValueError):
    """Different statement for the same provider, billing month and account."""


def _row_identity(row):
    # Classification hints do not change financial identity.
    return key(
        {
            k: v
            for k, v in row.items()
            if k not in {"sector", "installment_index", "installment_count"}
        }
    )


def check_statement(db, rows, provider, period, alias):
    sid = key(provider, period, alias)
    digest = key(sorted(_row_identity(r) for r in rows))
    existing = db.get("statements/" + sid)
    if existing and existing["digest"] != digest:
        raise StatementConflict("statement conflict")
    return sid, digest


@observe.measured("statement.reconcile", "STATEMENT_RECONCILIATION_FAILED")
def reconcile(db, rows, provider, period, alias, total=None):
    if total is not None and sum(r["amount"] for r in rows) != total:
        raise ValueError("total mismatch")
    sid, digest = check_statement(db, rows, provider, period, alias)
    record = dict(
        provider=provider, period=period, digest=digest, verified=total is not None
    )
    if db.get("statements/" + sid):
        if total is not None:
            db.put("statements/" + sid, record)
        return len(rows)
    pool = active(db)
    docs = {"statements/" + sid: record}
    counts = {}
    for row in rows:
        k = _row_identity(row)
        counts[k] = counts.get(k, 0) + 1
        ident = key(sid, k, counts[k])
        docs["transactions/" + ident] = ingest(
            db, dict(row, id=ident, statement=sid), pool
        )
    db.commit(docs)
    return len(rows)
