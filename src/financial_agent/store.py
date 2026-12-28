import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable, TypeVar
from zoneinfo import ZoneInfo

from . import observe

if TYPE_CHECKING:
    from .identity import UserContext

T = TypeVar("T")


def now():
    return datetime.now(ZoneInfo("Asia/Jerusalem"))


def key(*args):
    return hashlib.sha256(
        json.dumps(args, sort_keys=True, default=str).encode()
    ).hexdigest()[:32]


class Store:
    def __init__(self, root=None):
        self.cloud = not root and bool(os.getenv("PROJECT_ID"))
        self.owner = "personal"
        self.context: "UserContext | None" = None
        self.registry_root = self
        if self.cloud:
            from google.cloud import firestore, storage

            self.client = firestore.Client(project=os.environ["PROJECT_ID"])
            self.db = self.client.collection("users").document(self.owner)
            self.bucket = storage.Client().bucket(os.environ["BUCKET"])
        else:
            self.root = Path(root or ".data") / self.owner
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with self.conn() as c:
                c.execute("CREATE TABLE IF NOT EXISTS docs (k TEXT PRIMARY KEY,v TEXT)")

    def scoped(self, user: "UserContext") -> "Store":
        if self.owner != "personal" or not re.fullmatch(r"[a-f0-9]{32}", user.uid):
            raise PermissionError("invalid workspace")
        db = copy(self)
        db.context = user
        db.owner = user.uid
        if self.cloud:
            db.db = self.client.collection("users").document(user.uid)
        else:
            db.root = self.root.parent / user.uid
            db.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with db.conn() as c:
                c.execute("CREATE TABLE IF NOT EXISTS docs (k TEXT PRIMARY KEY,v TEXT)")
        return db

    def object_key(self, k: str) -> str:
        if any(part in ("", ".", "..") for part in k.split("/")) or "\\" in k:
            raise ValueError("invalid file path")
        if self.context is None:
            return self.owner + "/" + k
        group, rest = k.split("/", 1)
        if group not in ("raw", "reports", "documents", "conversations"):
            raise ValueError("invalid file group")
        return f"members/{group}/{self.owner}/{rest}"

    @contextmanager
    def conn(self):
        with closing(sqlite3.connect(self.root / "ledger.sqlite", timeout=10)) as db:
            with db:
                yield db

    @observe.measured("store.get")
    def get(self, k, default=None):
        if self.cloud:
            v = (
                self.db.collection(k.split("/")[0])
                .document(k.split("/")[1])
                .get()
                .to_dict()
            )
        else:
            with self.conn() as c:
                r = c.execute("SELECT v FROM docs WHERE k=?", (k,)).fetchone()
            v = json.loads(r[0]) if r else None
        return default if v is None else v

    @observe.measured("store.all")
    def all(self, table):
        if self.cloud:
            return [d.to_dict() for d in self.db.collection(table).stream()]
        with self.conn() as c:
            return [
                json.loads(row[0])
                for row in c.execute(
                    "SELECT v FROM docs WHERE k LIKE ?", (table + "/%",)
                )
            ]

    def merchant_rules(self):
        if self.cloud:
            return {
                "rules/" + doc.id: doc.to_dict()
                for doc in self.db.collection("rules").stream()
            }
        with self.conn() as c:
            return {
                k: json.loads(v)
                for k, v in c.execute("SELECT k,v FROM docs WHERE k LIKE 'rules/%'")
            }

    @observe.measured("store.put")
    def put(self, k, v, create=False):
        if self.cloud:
            from google.api_core.exceptions import AlreadyExists

            ref = self.db.collection(k.split("/")[0]).document(k.split("/")[1])
            try:
                ref.create(v) if create else ref.set(v)
            except AlreadyExists:
                return False
            return True
        with self.conn() as c:
            return bool(
                c.execute(
                    ("INSERT OR IGNORE" if create else "INSERT OR REPLACE")
                    + " INTO docs VALUES(?,?)",
                    (k, json.dumps(v)),
                ).rowcount
            )

    @observe.measured("storage.file")
    def file(self, k, data=None):
        path = self.object_key(k)
        if self.cloud:
            blob = self.bucket.blob(path)
            if data is None:
                return blob.download_as_bytes()
            blob.upload_from_string(data)
        else:
            p = self.root / k
            if data is None:
                return p.read_bytes()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)

    @observe.measured("storage.remove")
    def remove(self, k):
        path = self.object_key(k)
        if self.cloud:
            from google.api_core.exceptions import NotFound

            try:
                self.bucket.blob(path).delete()
            except NotFound:
                return
        else:
            (self.root / k).unlink(missing_ok=True)

    @observe.measured("store.commit")
    def commit(self, docs):
        if self.cloud:
            batch = self.client.batch()
            for path, value in docs.items():
                table, ident = path.split("/")
                batch.set(self.db.collection(table).document(ident), value)
            batch.commit()
        else:
            with self.conn() as c:
                c.executemany(
                    "INSERT OR REPLACE INTO docs VALUES(?,?)",
                    [(k, json.dumps(v)) for k, v in docs.items()],
                )

    def delete(self, k: str) -> None:
        if self.cloud:
            table, ident = k.split("/")
            self.db.collection(table).document(ident).delete()
        else:
            with self.conn() as c:
                c.execute("DELETE FROM docs WHERE k=?", (k,))

    def size(self, k: str) -> int:
        path = self.object_key(k)
        if self.cloud:
            blob = self.bucket.get_blob(path)
            return int(blob.size) if blob else 0
        p = self.root / k
        return p.stat().st_size if p.exists() else 0

    def keys(self, table: str) -> list[str]:
        if self.cloud:
            return [table + "/" + doc.id for doc in self.db.collection(table).stream()]
        with self.conn() as c:
            return [
                row[0]
                for row in c.execute(
                    "SELECT k FROM docs WHERE k LIKE ?", (table + "/%",)
                )
            ]

    def report_ids(self) -> list[str]:
        if self.cloud:
            return [doc.id for doc in self.db.collection("reports").stream()]
        with self.conn() as connection:
            return [
                row[0].split("/")[1]
                for row in connection.execute(
                    "SELECT k FROM docs WHERE k LIKE 'reports/%'"
                )
            ]

    def update_atomic(self, path: str, change: Callable[[dict], T]) -> T:
        """Run a pure read/modify/write callback, returning its result after commit."""
        if self.cloud:
            from google.cloud import firestore

            group, ident = path.split("/")
            ref = self.db.collection(group).document(ident)

            @firestore.transactional
            def update(tx):
                data = ref.get(transaction=tx).to_dict() or {}
                result = change(data)
                tx.set(ref, data)
                return result

            return update(self.client.transaction())
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT v FROM docs WHERE k=?", (path,)).fetchone()
            data = json.loads(row[0]) if row else {}
            result = change(data)
            c.execute(
                "INSERT OR REPLACE INTO docs VALUES(?,?)", (path, json.dumps(data))
            )
            return result

    def commit_checked(self, checks: dict[str, str], docs: dict[str, dict]) -> bool:
        """Compare version digests and consume the approval in the same transaction."""
        if self.cloud:
            from google.cloud import firestore

            def ref(path):
                group, ident = path.split("/")
                return self.db.collection(group).document(ident)

            @firestore.transactional
            def apply(tx):
                for path, expected in checks.items():
                    if key(ref(path).get(transaction=tx).to_dict()) != expected:
                        return False
                for path, value in docs.items():
                    tx.set(ref(path), value)
                return True

            return apply(self.client.transaction())
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for path, expected in checks.items():
                row = c.execute("SELECT v FROM docs WHERE k=?", (path,)).fetchone()
                if key(json.loads(row[0]) if row else None) != expected:
                    return False
            c.executemany(
                "INSERT OR REPLACE INTO docs VALUES(?,?)",
                [(k, json.dumps(v)) for k, v in docs.items()],
            )
            return True
