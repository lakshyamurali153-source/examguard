"""Turns a stream of 'present / not present' frames into ONE event per continuous occurrence.

Plain meaning: it is a stopwatch per problem type. It starts when the problem appears,
raises an alert after 2 s, and closes the event when the problem has been gone for 0.7 s.
No camera code here, so it is easy to unit-test.
"""


class ConditionTracker:
    def __init__(self, kind, min_seconds, grace_seconds):
        self.kind = kind
        self.min_seconds = min_seconds
        self.grace = grace_seconds
        self.reset()

    def reset(self):
        self.start = None
        self.last_seen = None
        self.alerted = False
        self.best_conf = None
        self.evidence = None

    def update(self, present, now, conf=None):
        """Call once per frame. Returns (signal, data).
        signal 'ALERT' = just crossed min_seconds (save evidence now)
        signal 'CLOSE' = event finished, data holds start/end/duration/confidence/evidence."""
        if present:
            self.last_seen = now
            if conf is not None:
                self.best_conf = conf if self.best_conf is None else max(self.best_conf, conf)
            if self.start is None:
                self.start = now
            if not self.alerted and (now - self.start).total_seconds() >= self.min_seconds:
                self.alerted = True
                return "ALERT", None
            return None, None

        if self.start is not None and (now - self.last_seen).total_seconds() > self.grace:
            data = self._close()
            if data:
                return "CLOSE", data
        return None, None

    def flush(self):
        """Close an open event (used when monitoring stops)."""
        return self._close() if self.start is not None else None

    def _close(self):
        data = None
        if self.alerted:
            data = {
                "start": self.start,
                "end": self.last_seen,
                "duration": round((self.last_seen - self.start).total_seconds(), 2),
                "confidence": self.best_conf,
                "evidence": self.evidence,
            }
        self.reset()
        return data
