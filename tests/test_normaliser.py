from datetime import datetime, timedelta
import pytest
import config, normaliser
from fake_store import FakeStore

NOW = datetime(2026, 12, 8, 10, 0, 0)
T0 = datetime(2026, 12, 8, 9, 30, 0)


@pytest.fixture
def store(): return FakeStore(NOW - timedelta(hours=1))

@pytest.fixture(autouse=True)
def evidence_dir(tmp_path, monkeypatch):
    (tmp_path / "evidence").mkdir()
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "EVIDENCE_DIR", tmp_path / "evidence")
    return tmp_path

def raw(**over):
    e = {"event_id": "e1", "session_id": "S1", "event_type": "PHONE_DETECTED",
         "started_at": T0.isoformat() + "Z", "ended_at": (T0 + timedelta(seconds=3)).isoformat() + "Z",
         "duration_seconds": 3, "confidence": 0.9, "source": "LIVE_CAMERA", "evidence_path": None}
    e.update(over); return e

def run(store, r): return normaliser.process_event(r, store, now=NOW)


# ----- validation -----
def test_valid_event_is_stored(store):
    assert run(store, raw())["result"] == "STORED" and len(store.events) == 1

@pytest.mark.parametrize("bad", [
    {"event_type": "DANCING"}, {"session_id": "NOPE"}, {"source": "BROWSER"},
    {"ended_at": (T0 - timedelta(seconds=1)).isoformat() + "Z"},
    {"started_at": "not-a-date"}, {"confidence": 1.2}, {"confidence": -0.1},
    {"duration_seconds": 50},
    {"started_at": (NOW + timedelta(minutes=5)).isoformat() + "Z",
     "ended_at": (NOW + timedelta(minutes=5, seconds=3)).isoformat() + "Z"},
])
def test_invalid_events_rejected(store, bad):
    assert run(store, raw(**bad))["result"] == "REJECTED"
    assert store.events == [] and store.log[-1][0] == "REJECTED"

def test_missing_field_rejected(store):
    r = raw(); del r["session_id"]
    assert run(store, r)["result"] == "REJECTED"

def test_duration_boundary(store):
    ok = raw(ended_at=(T0 + timedelta(seconds=2)).isoformat() + "Z", duration_seconds=2)
    short = raw(event_id="e2", started_at=(T0 + timedelta(hours=1)).isoformat() + "Z",
                ended_at=(T0 + timedelta(hours=1, seconds=1.99)).isoformat() + "Z", duration_seconds=1.99)
    assert run(store, ok)["result"] == "STORED"
    assert normaliser.validate(short, store, NOW + timedelta(hours=2))[1] is not None

def test_event_before_session_rejected(store):
    early = (NOW - timedelta(hours=2)).isoformat() + "Z"
    r = raw(started_at=early, ended_at=(NOW - timedelta(hours=2) + timedelta(seconds=3)).isoformat() + "Z")
    assert run(store, r)["result"] == "REJECTED"

# ----- confirmed vs uncertain boundary -----
def test_confidence_boundary(store):
    assert run(store, raw(confidence=0.85))["result"] == "STORED"
    assert store.events[0]["status"] == "CONFIRMED"
    store2 = FakeStore(NOW - timedelta(hours=1))
    run(store2, raw(confidence=0.849))
    assert store2.events[0]["status"] == "UNCERTAIN"

def test_default_confidence_used_when_missing(store):
    run(store, raw(event_type="FACE_MISSING", confidence=None))
    assert store.events[0]["confidence"] == 0.9 and store.events[0]["status"] == "CONFIRMED"

# ----- duplicates and grouping -----
def test_exact_duplicate_ignored(store):
    run(store, raw())
    assert run(store, raw(event_id="e2"))["result"] == "DUPLICATE"
    assert len(store.events) == 1

def test_merge_at_gap_boundary(store):
    run(store, raw())                                           # ends T0+3
    nxt = T0 + timedelta(seconds=8)                             # gap exactly 5 s -> merge
    r = raw(event_id="e2", started_at=nxt.isoformat() + "Z",
            ended_at=(nxt + timedelta(seconds=3)).isoformat() + "Z", confidence=0.95)
    assert run(store, r)["result"] == "MERGED"
    e = store.events[0]
    assert e["occurrences"] == 2 and e["duration_seconds"] == 6 and e["confidence"] == 0.95

def test_no_merge_beyond_gap(store):
    run(store, raw())
    nxt = T0 + timedelta(seconds=8.01)
    r = raw(event_id="e2", started_at=nxt.isoformat() + "Z", ended_at=(nxt + timedelta(seconds=3)).isoformat() + "Z")
    assert run(store, r)["result"] == "STORED" and len(store.events) == 2

def test_different_type_not_merged(store):
    run(store, raw())
    assert run(store, raw(event_id="e2", event_type="FACE_MISSING"))["result"] == "STORED"

# ----- evidence -----
def test_missing_evidence_flagged_for_camera(store):
    run(store, raw())
    assert store.events[0]["evidence_status"] == "MISSING"

def test_browser_event_needs_no_evidence(store):
    run(store, raw(event_type="TAB_SWITCH", source="BROWSER", duration_seconds=3))
    assert store.events[0]["evidence_status"] == "NOT_REQUIRED"

def test_valid_evidence_attached(store, evidence_dir):
    (evidence_dir / "evidence" / "a.jpg").write_bytes(b"jpgdata")
    run(store, raw(evidence_path="evidence/a.jpg"))
    assert store.events[0]["evidence_status"] == "ATTACHED"

def test_evidence_file_not_on_disk_is_missing(store):
    run(store, raw(evidence_path="evidence/ghost.jpg"))
    assert store.events[0]["evidence_status"] == "MISSING" and store.events[0]["evidence_path"] is None

def test_evidence_path_traversal_rejected(store, evidence_dir):
    (evidence_dir / "secret.jpg").write_bytes(b"x")
    assert run(store, raw(evidence_path="evidence/../secret.jpg"))["result"] == "REJECTED"

def test_evidence_wrong_type_rejected(store, evidence_dir):
    (evidence_dir / "evidence" / "a.exe").write_bytes(b"x")
    assert run(store, raw(evidence_path="evidence/a.exe"))["result"] == "REJECTED"
