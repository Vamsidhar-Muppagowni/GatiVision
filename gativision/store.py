"""Transactional local passage processing. All amounts are integer paise."""
import hashlib
import math
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .vision import ROOT

TOLL = {"car": 8500, "bus": 22000, "truck": 27500}
PARKING = {"car": 2000, "bus": 5000, "truck": 6000}
SCHEMA = """
CREATE TABLE IF NOT EXISTS vehicles(plate TEXT PRIMARY KEY, class TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS challans(id TEXT PRIMARY KEY, plate TEXT REFERENCES vehicles, reason TEXT, amount_paise INTEGER);
CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, fingerprint TEXT, kind TEXT, at INTEGER,
    candidate TEXT, score REAL, reason TEXT, plate TEXT, status TEXT, amount_paise INTEGER, image BLOB);
CREATE TABLE IF NOT EXISTS parking(plate TEXT PRIMARY KEY REFERENCES vehicles, entered INTEGER);
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, plate TEXT REFERENCES vehicles, amount_paise INTEGER, at INTEGER);
CREATE TABLE IF NOT EXISTS reviews(scan_id TEXT PRIMARY KEY REFERENCES scans, decision TEXT, note TEXT, at INTEGER);
"""


class Conflict(Exception):
    pass


@contextmanager
def database():
    path = Path(os.environ.get("GATIVISION_DB", ROOT / "runtime/gativision.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        with conn:
            yield conn
    finally:
        conn.close()


def initialize():
    with database() as db:
        db.executescript(SCHEMA)
        db.executemany("INSERT OR IGNORE INTO vehicles VALUES (?,?)",
                       [("KA01AB1234", "car"), ("TS09CD4567", "bus"), ("MH12EF6789", "truck")])
        db.execute("INSERT OR IGNORE INTO challans VALUES ('SIM-001','KA01AB1234','Parking violation',50000)")


def get_scan(db, key):
    row = db.execute("""SELECT id,kind,at,candidate,score,reason,plate,status,amount_paise
                        FROM scans WHERE id=?""", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    return dict(row)


def vehicle(db, plate):
    row = db.execute('SELECT * FROM vehicles WHERE plate=?', (plate,)).fetchone()
    if not row:
        raise KeyError(plate)
    charges = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM scans WHERE plate=?", (plate,)).fetchone()[0]
    challans = [dict(item) for item in db.execute("SELECT id,reason,amount_paise FROM challans WHERE plate=?", (plate,))]
    paid = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM receipts WHERE plate=?", (plate,)).fetchone()[0]
    charges -= paid
    return dict(**dict(row), challans=challans, passage_dues_paise=charges,
                total_dues_paise=charges + sum(c["amount_paise"] for c in challans))


def apply(db, key, plate):
    scan = get_scan(db, key)
    registered = db.execute("SELECT class FROM vehicles WHERE plate=?", (plate,)).fetchone()
    if not registered:
        raise Conflict("Unknown registration")
    category = registered[0]
    amount = 0
    kind = scan["kind"]
    if kind == "toll":
        amount = TOLL[category]
    else:
        active = db.execute("SELECT entered FROM parking WHERE plate=?", (plate,)).fetchone()
        latest = db.execute("""SELECT MAX(at) FROM scans WHERE plate=? AND kind LIKE 'parking_%'
                               AND status='posted'""", (plate,)).fetchone()[0]
        if latest is not None and scan["at"] < latest:
            raise Conflict("A later parking event has already posted")
        if kind == "parking_entry":
            if active:
                raise Conflict("Parking session already open")
            db.execute("INSERT INTO parking VALUES (?,?)", (plate, scan["at"]))
        elif kind == "parking_exit":
            if not active:
                raise Conflict("No open parking session")
            hours = max(1, math.ceil((scan["at"] - active[0]) / 3600))
            amount = hours * PARKING[category]
            db.execute("DELETE FROM parking WHERE plate=?", (plate,))
        else:
            raise ValueError("Invalid event kind")
    db.execute("UPDATE scans SET plate=?, status='posted', amount_paise=?, image=NULL WHERE id=?", (plate, amount, key))


def record(key, kind, image, result, at=None, source="crop"):
    digest = hashlib.sha256(kind.encode() + source.encode() + image).hexdigest()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT fingerprint FROM scans WHERE id=?", (key,)).fetchone()
        if existing:
            if existing[0] != digest:
                raise Conflict("Event ID already used for a different scan")
            return get_scan(db, key)
        db.execute("""INSERT INTO scans VALUES (?,?,?,?,?,?,?,NULL,'review',0,?)""",
                   (key, digest, kind, int(time.time()) if at is None else at,
                    result["candidate"], result["score"], result["reason"], image))
        if not result["reason"]:
            try:
                apply(db, key, result["candidate"])
            except Conflict as exc:
                db.execute("UPDATE scans SET reason=? WHERE id=?", (str(exc), key))
        return get_scan(db, key)


def review(key, plate, note):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if get_scan(db, key)["status"] != "review":
            raise Conflict("Scan already resolved")
        if plate:
            apply(db, key, plate)
        else:
            db.execute("UPDATE scans SET status='dismissed', image=NULL WHERE id=?", (key,))
        db.execute("INSERT INTO reviews VALUES (?,?,?,?)", (key, plate or "dismiss", note, int(time.time())))
        return get_scan(db, key)


def settle(key, plate, amount_paise):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM receipts WHERE id=?", (key,)).fetchone()
        if existing:
            if existing["plate"] != plate or existing["amount_paise"] != amount_paise:
                raise Conflict("Receipt ID already used for a different payment")
            return dict(existing)
        if vehicle(db, plate)["passage_dues_paise"] != amount_paise:
            raise Conflict("Passage balance changed. Refresh the vehicle record.")
        at = int(time.time())
        db.execute("INSERT INTO receipts VALUES (?,?,?,?)", (key, plate, amount_paise, at))
        return dict(id=key, plate=plate, amount_paise=amount_paise, at=at)
