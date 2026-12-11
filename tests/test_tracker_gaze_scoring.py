from datetime import datetime, timedelta
from types import SimpleNamespace
import config, gaze, scoring
from tracker import ConditionTracker

T = datetime(2026, 12, 8, 10, 0, 0)
def at(s): return T + timedelta(seconds=s)

# ----- tracker -----
def test_alert_after_min_seconds_then_one_close_event():
    t = ConditionTracker("X", 2.0, 0.7)
    assert t.update(True, at(0))[0] is None
    assert t.update(True, at(1.9))[0] is None
    assert t.update(True, at(2.0))[0] == "ALERT"
    assert t.update(True, at(5))[0] is None            # no second alert
    sig, data = t.update(False, at(6))                 # gone > 0.7 s
    assert sig == "CLOSE" and data["duration"] == 5.0

def test_short_flicker_does_not_split_event():
    t = ConditionTracker("X", 2.0, 0.7)
    for s in (0, 1, 2): t.update(True, at(s))
    assert t.update(False, at(2.3))[0] is None         # 0.3 s gap: ignored
    t.update(True, at(2.5)); t.update(True, at(4))
    sig, data = t.update(False, at(5))
    assert sig == "CLOSE" and data["duration"] == 4.0

def test_event_shorter_than_min_is_never_emitted():
    t = ConditionTracker("X", 2.0, 0.7)
    t.update(True, at(0)); t.update(True, at(1))
    assert t.update(False, at(3)) == (None, None)

def test_flush_closes_open_event():
    t = ConditionTracker("X", 2.0, 0.7)
    for s in (0, 1, 2, 3): t.update(True, at(s), 0.8)
    assert t.flush()["confidence"] == 0.8

# ----- gaze -----
def face(nose_x=0.5, iris_shift=0.0, nose_y=0.55):
    lm = [SimpleNamespace(x=0.5, y=0.5) for _ in range(478)]
    lm[gaze.CHEEK_A].x, lm[gaze.CHEEK_B].x = 0.4, 0.6
    lm[gaze.NOSE].x, lm[gaze.NOSE].y = nose_x, nose_y
    lm[gaze.FOREHEAD].y, lm[gaze.CHIN].y = 0.3, 0.8
    lm[gaze.R_OUTER].x, lm[gaze.R_INNER].x = 0.42, 0.48
    lm[gaze.L_INNER].x, lm[gaze.L_OUTER].x = 0.52, 0.58
    lm[gaze.R_IRIS].x, lm[gaze.L_IRIS].x = 0.45 + iris_shift, 0.55 + iris_shift
    return lm

def calibrated():
    d = gaze.LookAwayDetector()
    for _ in range(config.CALIBRATION_FRAMES): d.update(gaze.measure(face()))
    return d

def test_calibration_then_straight_is_not_away():
    d = calibrated()
    assert not d.calibrating
    assert d.update(gaze.measure(face()))[0] is False

def test_head_turn_detected_even_for_small_face():
    d = calibrated()
    for _ in range(config.SMOOTH_FRAMES): res = d.update(gaze.measure(face(nose_x=0.57)))
    assert res[0] is True and res[1] > 1

def test_eyes_only_look_away_detected():
    d = calibrated()
    for _ in range(config.SMOOTH_FRAMES): res = d.update(gaze.measure(face(iris_shift=0.012)))
    assert res[0] is True

def test_small_jitter_ignored():
    d = calibrated()
    for _ in range(config.SMOOTH_FRAMES): res = d.update(gaze.measure(face(nose_x=0.505)))
    assert res[0] is False

# ----- scoring -----
def test_score_contributions_and_cap():
    ev = [{"event_type": "PHONE_DETECTED", "status": "CONFIRMED"}] * 5 + \
         [{"event_type": "TAB_SWITCH", "status": "UNCERTAIN"}] * 2
    r = scoring.score_session(ev)
    phone = next(x for x in r["rules"] if x["event_type"] == "PHONE_DETECTED")
    tab = next(x for x in r["rules"] if x["event_type"] == "TAB_SWITCH")
    assert phone["contribution"] == 30            # 5*15=75 capped at 30
    assert tab["contribution"] == 8               # 2 uncertain * 0.5 * 8
    assert r["score"] == 62 and r["risk"] == "MEDIUM"
    assert r["config_version"] == config.SCORING_VERSION

def test_clean_session_scores_100():
    assert scoring.score_session([])["score"] == 100
