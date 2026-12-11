"""Team 3: event validation, normalisation, grouping, de-duplication and evidence checks.

Plain meaning: every event from the camera or browser passes through this "gatekeeper"
before it is allowed into the database. Bad events are rejected (and logged),
repeats are ignored, close-together events are merged into one.

It talks to the database only through a 'store' object, so unit tests can use a fake store.
"""
import hashlib
import math
from datetime import datetime, timedelta, timezone

import config


# ---------- small time helpers ----------
def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)      # naive UTC


def parse_time(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def to_iso(dt):
    return dt.isoformat(timespec="milliseconds") + "Z"


# ---------- step 1: evidence check ----------
def check_evidence(path, event_type):
    """Returns (clean_path, evidence_status, error)."""
    if not path:
        status = "NOT_REQUIRED" if config.EVENT_SOURCE[event_type] == "BROWSER" else "MISSING"
        return None, status, None
    folder = config.EVIDENCE_DIR.resolve()
    full = (config.BASE / str(path)).resolve()
    if folder not in full.parents:                       # blocks ../../secret.txt tricks
        return None, None, "evidence path is outside the evidence folder"
    if full.suffix.lower() not in config.EVIDENCE_EXTENSIONS:
        return None, None, "evidence file type not allowed"
    if not full.is_file():
        return None, "MISSING", None                     # event kept, flagged as missing evidence
    size = full.stat().st_size
    if size == 0 or size > config.MAX_EVIDENCE_BYTES:
        return None, None, "evidence file is empty or too large"
    return full.relative_to(config.BASE).as_posix(), "ATTACHED", None


# ---------- step 2: validation ----------
def validate(raw, store, now=None):
    """Returns (clean_event, None) or (None, reason)."""
    now = now or utcnow()
    if not isinstance(raw, dict):
        return None, "event is not a JSON object"
    for field in ("session_id", "event_type", "started_at", "ended_at"):
        if not raw.get(field):
            return None, f"missing field: {field}"

    etype = str(raw["event_type"]).strip().upper()
    if etype not in config.EVENT_TYPES:
        return None, f"unknown event_type: {etype}"
    source = str(raw.get("source", "")).strip().upper()
    if source != config.EVENT_SOURCE[etype]:
        return None, f"source '{source or 'missing'}' is not allowed for {etype}"

    try:
        start, end = parse_time(raw["started_at"]), parse_time(raw["ended_at"])
    except (ValueError, TypeError):
        return None, "timestamp is not valid ISO-8601"
    if end < start:
        return None, "ended_at is before started_at"
    if end > now + timedelta(seconds=config.FUTURE_TOLERANCE_SECONDS):
        return None, "timestamp is in the future"

    duration = round((end - start).total_seconds(), 2)
    given = raw.get("duration_seconds")
    if given is not None:
        try:
            given = float(given)
        except (ValueError, TypeError):
            return None, "duration_seconds is not a number"
        if not math.isfinite(given) or abs(given - duration) > 1.0:
            return None, "duration does not match start/end"
    if duration < config.MIN_DURATION[etype]:
        return None, f"duration {duration}s is below the minimum for {etype}"

    conf = raw.get("confidence")
    if conf is None:
        conf = config.DEFAULT_CONFIDENCE[etype]
    else:
        try:
            conf = float(conf)
        except (ValueError, TypeError):
            return None, "confidence is not a number"
        if not (0.0 <= conf <= 1.0):
            return None, "confidence must be between 0 and 1"

    session = store.get_session(raw["session_id"])
    if not session:
        return None, "unknown session_id"
    if start < session["started_at"] - timedelta(seconds=config.SESSION_TOLERANCE_SECONDS):
        return None, "event started before the session"
    if session.get("ended_at") and end > session["ended_at"] + timedelta(seconds=10):
        return None, "event is after the session ended"

    evidence, evidence_status, err = check_evidence(raw.get("evidence_path"), etype)
    if err:
        return None, err

    return {
        "event_id": str(raw.get("event_id") or ""),
        "session_id": str(raw["session_id"]),
        "event_type": etype,
        "started_at": start,
        "ended_at": end,
        "duration_seconds": duration,
        "confidence": round(conf, 3),
        "status": "CONFIRMED" if conf >= config.CONFIRM_THRESHOLD else "UNCERTAIN",
        "source": source,
        "evidence_path": evidence,
        "evidence_status": evidence_status,
        "occurrences": 1,
    }, None


def fingerprint(ev):
    """Same session + type + source + start second = same event (catches Kafka re-delivery)."""
    text = f"{ev['session_id']}|{ev['event_type']}|{ev['source']}|{ev['started_at'].strftime('%Y-%m-%d %H:%M:%S')}"
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- step 3: the whole pipeline ----------
def process_event(raw, store, meta=None, now=None):
    """validate -> de-duplicate -> group -> store. Returns {'result': ..., 'reason': ...}."""
    meta = meta or {}
    sid = raw.get("session_id") if isinstance(raw, dict) else None
    eid = raw.get("event_id") if isinstance(raw, dict) else None

    ev, error = validate(raw, store, now)
    if error:
        store.audit(sid, eid, "REJECTED", error)
        return {"result": "REJECTED", "reason": error}

    ev["fingerprint"] = fingerprint(ev)
    ev["kafka_partition"] = meta.get("partition")
    ev["kafka_offset"] = meta.get("offset")

    if store.find_by_fingerprint(ev["fingerprint"]):
        store.audit(sid, eid, "DUPLICATE_IGNORED", "same fingerprint already stored")
        return {"result": "DUPLICATE", "reason": "already stored"}

    gap = timedelta(seconds=config.MERGE_GAP_SECONDS)
    old = store.find_mergeable(ev["session_id"], ev["event_type"], ev["started_at"], ev["ended_at"], gap)
    if old:
        if old["started_at"] <= ev["started_at"] and ev["ended_at"] <= old["ended_at"]:
            store.audit(sid, eid, "DUPLICATE_IGNORED", f"already covered by {old['event_id']}")
            return {"result": "DUPLICATE", "reason": "already covered by an existing event"}
        new_conf = max(float(old["confidence"] or 0), ev["confidence"])
        store.update_event(old["event_id"], {
            "started_at": min(old["started_at"], ev["started_at"]),
            "ended_at": max(old["ended_at"], ev["ended_at"]),
            "duration_seconds": round(float(old["duration_seconds"]) + ev["duration_seconds"], 2),
            "confidence": new_conf,
            "status": "CONFIRMED" if new_conf >= config.CONFIRM_THRESHOLD else "UNCERTAIN",
            "occurrences": int(old["occurrences"]) + 1,
            "evidence_path": old["evidence_path"] or ev["evidence_path"],
            "evidence_status": "ATTACHED" if (old["evidence_path"] or ev["evidence_path"])
                               else old["evidence_status"],
        })
        store.audit(sid, old["event_id"], "MERGED", f"grouped with new event {eid}")
        return {"result": "MERGED", "event_id": old["event_id"]}

    store.insert_event(ev)
    store.audit(sid, ev["event_id"], "STORED", f"{ev['event_type']} {ev['status']}")
    return {"result": "STORED", "event_id": ev["event_id"]}
