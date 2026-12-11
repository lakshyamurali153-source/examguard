"""In-memory stand-in for MySQL so the tests run without any database."""
class FakeStore:
    def __init__(self, session_start, session_end=None):
        self.sessions = {"S1": {"session_id": "S1", "started_at": session_start, "ended_at": session_end}}
        self.events, self.log = [], []

    def get_session(self, sid): return self.sessions.get(sid)
    def find_by_fingerprint(self, fp): return next((e for e in self.events if e["fingerprint"] == fp), None)

    def find_mergeable(self, sid, etype, start, end, gap):
        for e in self.events:
            if (e["session_id"] == sid and e["event_type"] == etype
                    and e["started_at"] <= end + gap and e["ended_at"] >= start - gap):
                return e
        return None

    def insert_event(self, ev): self.events.append(dict(ev))
    def update_event(self, eid, fields):
        next(e for e in self.events if e["event_id"] == eid).update(fields)
    def audit(self, sid, eid, action, detail): self.log.append((action, detail))
