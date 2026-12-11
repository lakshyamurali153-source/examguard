"""MySQL storage. Tables: users, sessions, events, audit_log."""
from datetime import datetime
from decimal import Decimal

import mysql.connector

import auth
import config
import normaliser


def connect(with_db=True, timeout=5):
    cfg = dict(config.MYSQL)
    if not with_db:
        cfg.pop("database")
    return mysql.connector.connect(connection_timeout=timeout, **cfg)


def run(sql, params=(), fetch=False):
    conn = connect()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params)
        rows = cur.fetchall() if fetch else None
        conn.commit()
        return rows
    finally:
        conn.close()


def clean(row):
    """Make a DB row JSON-friendly (datetime -> text, Decimal -> number)."""
    out = {}
    for k, v in row.items():
        if isinstance(v, datetime):
            out[k] = normaliser.to_iso(v)
        elif isinstance(v, Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return out


def ping():
    try:
        conn = connect(timeout=2)
        conn.close()
        return True
    except Exception:
        return False


def init_db():
    conn = connect(with_db=False)
    conn.cursor().execute(f"CREATE DATABASE IF NOT EXISTS `{config.MYSQL['database']}`")
    conn.close()
    run("""CREATE TABLE IF NOT EXISTS sessions (
        session_id VARCHAR(40) PRIMARY KEY,
        started_at DATETIME(3) NOT NULL,
        ended_at DATETIME(3) NULL,
        status ENUM('ACTIVE','ENDED') NOT NULL DEFAULT 'ACTIVE',
        scoring_version VARCHAR(30) NOT NULL,
        student VARCHAR(50) NULL,
        deleted_at DATETIME(3) NULL)""")
    # older databases made by the previous version do not have the two new columns yet
    for col in ("student VARCHAR(50) NULL", "deleted_at DATETIME(3) NULL"):
        try:
            run(f"ALTER TABLE sessions ADD COLUMN {col}")
        except mysql.connector.Error:
            pass                                   # column already exists -> fine
    run("""CREATE TABLE IF NOT EXISTS users (
        username VARCHAR(50) PRIMARY KEY,
        password_hash VARCHAR(255) NOT NULL,
        role ENUM('student','proctor','admin') NOT NULL)""")
    seed_users()
    run("""CREATE TABLE IF NOT EXISTS events (
        event_id CHAR(36) PRIMARY KEY,
        session_id VARCHAR(40) NOT NULL,
        event_type VARCHAR(30) NOT NULL,
        started_at DATETIME(3) NOT NULL,
        ended_at DATETIME(3) NOT NULL,
        duration_seconds DECIMAL(8,2) NOT NULL,
        confidence DECIMAL(4,3) NULL,
        status ENUM('CONFIRMED','UNCERTAIN') NOT NULL,
        source VARCHAR(20) NOT NULL,
        evidence_path VARCHAR(255) NULL,
        evidence_status ENUM('ATTACHED','MISSING','NOT_REQUIRED') NOT NULL,
        occurrences INT NOT NULL DEFAULT 1,
        fingerprint CHAR(64) NOT NULL UNIQUE,
        kafka_partition INT NULL,
        kafka_offset BIGINT NULL,
        review_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_session_time (session_id, started_at),
        FOREIGN KEY (session_id) REFERENCES sessions(session_id))""")
    run("""CREATE TABLE IF NOT EXISTS audit_log (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        session_id VARCHAR(40) NULL,
        event_id VARCHAR(40) NULL,
        action VARCHAR(30) NOT NULL,
        detail VARCHAR(255) NULL,
        created_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3),
        INDEX idx_audit_session (session_id))""")


# ---------- users ----------
def seed_users():
    """Create the default accounts the first time (only if the table is empty)."""
    if run("SELECT COUNT(*) n FROM users", fetch=True)[0]["n"] == 0:
        for name, password, role in config.DEFAULT_USERS:
            run("INSERT INTO users (username, password_hash, role) VALUES (%s,%s,%s)",
                (name, auth.hash_password(password), role))


def get_user(username):
    rows = run("SELECT * FROM users WHERE username=%s", (username,), fetch=True)
    return rows[0] if rows else None


# ---------- fresh start ----------
def reset_trial_data():
    """Delete old trial data + evidence images. Users are kept. Order matters: events point to sessions."""
    run("DELETE FROM events")
    run("DELETE FROM audit_log")
    run("DELETE FROM sessions")
    for f in config.EVIDENCE_DIR.iterdir():
        if f.is_file() and f.name != ".gitkeep":
            f.unlink()


# ---------- sessions ----------
def create_session(student=None):
    now = normaliser.utcnow()
    sid = "LIVE-" + now.strftime("%Y%m%d-%H%M%S")
    run("INSERT INTO sessions (session_id, started_at, status, scoring_version, student) VALUES (%s,%s,'ACTIVE',%s,%s)",
        (sid, now, config.SCORING_VERSION, student))
    return sid


def end_session(sid):
    run("UPDATE sessions SET ended_at=%s, status='ENDED' WHERE session_id=%s", (normaliser.utcnow(), sid))


def list_sessions():
    rows = run("SELECT * FROM sessions WHERE deleted_at IS NULL ORDER BY started_at DESC LIMIT 50", fetch=True)
    return [clean(r) for r in rows]


def soft_delete_session(sid):
    """'Soft' delete = the row stays in MySQL but is hidden. Nothing is really lost."""
    run("UPDATE sessions SET deleted_at=%s WHERE session_id=%s AND deleted_at IS NULL", (normaliser.utcnow(), sid))


def log_audit(action, detail, sid=None):
    """Short helper for routes: write one line to audit_log."""
    MySQLStore().audit(sid, None, action, detail)


# ---------- read helpers for the dashboard ----------
def list_events(session_id):
    rows = run("SELECT * FROM events WHERE session_id=%s ORDER BY started_at DESC LIMIT 500",
               (session_id,), fetch=True)
    return [clean(r) for r in rows]


def list_audit(session_id, limit=15):
    rows = run("SELECT created_at, action, detail FROM audit_log WHERE session_id=%s ORDER BY id DESC LIMIT %s",
               (session_id, limit), fetch=True)
    return [clean(r) for r in rows]


def count_audit(session_id, action):
    rows = run("SELECT COUNT(*) n FROM audit_log WHERE session_id=%s AND action=%s",
               (session_id, action), fetch=True)
    return rows[0]["n"]


# ---------- the 'store' used by normaliser.py ----------
class MySQLStore:
    def get_session(self, sid):
        rows = run("SELECT * FROM sessions WHERE session_id=%s", (sid,), fetch=True)
        return rows[0] if rows else None

    def find_by_fingerprint(self, fp):
        rows = run("SELECT event_id FROM events WHERE fingerprint=%s", (fp,), fetch=True)
        return rows[0] if rows else None

    def find_mergeable(self, sid, etype, start, end, gap):
        rows = run("""SELECT * FROM events WHERE session_id=%s AND event_type=%s
                      AND started_at <= %s AND ended_at >= %s
                      ORDER BY ended_at DESC LIMIT 1""",
                   (sid, etype, end + gap, start - gap), fetch=True)
        return rows[0] if rows else None

    def insert_event(self, ev):
        cols = ["event_id", "session_id", "event_type", "started_at", "ended_at", "duration_seconds",
                "confidence", "status", "source", "evidence_path", "evidence_status", "occurrences",
                "fingerprint", "kafka_partition", "kafka_offset"]
        run(f"INSERT INTO events ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})",
            tuple(ev[c] for c in cols))

    def update_event(self, event_id, fields):
        sets = ", ".join(f"{k}=%s" for k in fields)
        run(f"UPDATE events SET {sets} WHERE event_id=%s", (*fields.values(), event_id))

    def audit(self, sid, event_id, action, detail):
        # session_id column has no foreign key on purpose: rejected events may carry a bad session id
        run("INSERT INTO audit_log (session_id, event_id, action, detail) VALUES (%s,%s,%s,%s)",
            (str(sid)[:40] if sid else None, str(event_id)[:40] if event_id else None, action, str(detail)[:255]))
