"""ExamGuard Flask server: routes only. The real work is in the other files."""
import csv
import io
import sys
import time
import uuid
from datetime import timedelta

from flask import (Flask, Response, jsonify, redirect, render_template, request, send_from_directory,
                   session)

import auth
import config
import database
import kafka_bus
import normaliser
import scoring
from auth import login_required
from camera_monitor import CameraMonitor

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
monitor = CameraMonitor()
state = {"session_id": None}
_ping = {"at": 0, "ok": False}


def mysql_ok():
    if time.time() - _ping["at"] > 5:           # check MySQL at most every 5 seconds
        _ping.update(at=time.time(), ok=database.ping())
    return _ping["ok"]


# ---------- login / logout / pages ----------
@app.route("/")
def home():
    role = session.get("role")
    if role is None:
        return redirect("/login")
    return redirect("/exam" if role == "student" else "/dashboard")      # each role has its own page


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        name = request.form.get("username", "").strip()
        user = database.get_user(name)
        if user and auth.password_ok(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user"], session["role"] = user["username"], user["role"]
            database.log_audit("LOGIN_OK", f"{user['username']} ({user['role']})")
            return redirect("/")
        database.log_audit("LOGIN_FAILED", f"username={name[:30]}")        # never log the password
        error = "Wrong username or password"
    return render_template("login.html", error=error)


@app.get("/logout")
def logout():
    if session.get("user"):
        database.log_audit("LOGOUT", session["user"])
    session.clear()
    return redirect("/login")


@app.get("/exam")
@login_required("student")
def exam_page():
    return render_template("exam.html", user=session["user"])


@app.get("/dashboard")
@login_required("proctor", "admin")
def dashboard_page():
    return render_template("dashboard.html", user=session["user"], role=session["role"])


@app.route("/video")
@login_required("student", "proctor", "admin")
def video():
    return Response(monitor.frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


# ---------- start / stop ----------
@app.post("/api/start")
@login_required("student")                       # only a student starts an exam
def start():
    if state["session_id"]:
        return jsonify(ok=True, session_id=state["session_id"], message="already running")
    sid = database.create_session(student=session["user"])
    state["session_id"] = sid
    monitor.start(sid)
    return jsonify(ok=True, session_id=sid)


@app.post("/api/stop")
@login_required("student", "proctor", "admin")
def stop():
    sid = state["session_id"]
    monitor.stop()
    if sid:
        database.end_session(sid)
    state["session_id"] = None
    return jsonify(ok=True, session_id=sid)


@app.post("/api/recalibrate")
@login_required("proctor", "admin")
def recalibrate():
    monitor.recalibrate()
    return jsonify(ok=True)


# ---------- browser events (tab switch, focus loss, fullscreen exit) ----------
@app.post("/api/browser-event")
@login_required("student")
def browser_event():
    sid = state["session_id"]
    data = request.get_json(silent=True) or {}
    if not sid:
        return jsonify(ok=False, error="no active session"), 400
    try:
        duration = float(data.get("duration_seconds"))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="duration_seconds must be a number"), 400
    if not (0 <= duration <= 86400):
        return jsonify(ok=False, error="duration out of range"), 400

    end = normaliser.utcnow()                    # we trust OUR clock, not the browser's
    raw = {
        "event_id": str(uuid.uuid4()),
        "session_id": sid,
        "event_type": str(data.get("event_type", "")).upper(),
        "started_at": normaliser.to_iso(end - timedelta(seconds=duration)),
        "ended_at": normaliser.to_iso(end),
        "duration_seconds": duration,
        "confidence": None,
        "source": "BROWSER",
        "evidence_path": None,
    }
    return jsonify(ok=True, **kafka_bus.publish(raw))


# ---------- data for the dashboard ----------
@app.get("/api/live")
@login_required("proctor", "admin")
def live():
    return jsonify(running=bool(state["session_id"]), session_id=state["session_id"],
                   calibrating=monitor.calibrating and bool(state["session_id"]),
                   faces=monitor.faces, camera_error=monitor.error,
                   alerts=monitor.active_alerts() if state["session_id"] else [],
                   mysql=mysql_ok(), kafka=kafka_bus.status)


@app.get("/api/sessions")
@login_required("proctor", "admin")
def sessions():
    return jsonify(database.list_sessions())


@app.get("/api/events")
@login_required("proctor", "admin")
def events():
    sid = request.args.get("session_id")
    return jsonify(database.list_events(sid) if sid else [])


@app.get("/api/report/<sid>")
@login_required("proctor", "admin")
def report(sid):
    events = database.list_events(sid)
    sessions_ = [s for s in database.list_sessions() if s["session_id"] == sid]
    by_type = {}
    for e in events:
        by_type[e["event_type"]] = by_type.get(e["event_type"], 0) + 1
    return jsonify(
        session=sessions_[0] if sessions_ else None,
        total_events=len(events),
        confirmed=sum(1 for e in events if e["status"] == "CONFIRMED"),
        uncertain=sum(1 for e in events if e["status"] == "UNCERTAIN"),
        flagged_seconds=round(sum(e["duration_seconds"] for e in events), 1),
        with_evidence=sum(1 for e in events if e["evidence_status"] == "ATTACHED"),
        missing_evidence=sum(1 for e in events if e["evidence_status"] == "MISSING"),
        rejected=database.count_audit(sid, "REJECTED"),
        duplicates=database.count_audit(sid, "DUPLICATE_IGNORED"),
        by_type=by_type,
        scoring=scoring.score_session(events),
        audit=database.list_audit(sid))


@app.get("/api/export/<sid>")
@login_required("proctor", "admin")
def export(sid):
    events = database.list_events(sid)
    buf = io.StringIO()
    if events:
        writer = csv.DictWriter(buf, fieldnames=events[0].keys())
        writer.writeheader()
        writer.writerows(events)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={sid}.csv"})


@app.delete("/api/session/<sid>")
@login_required("admin")                         # ONLY the admin can delete
def delete_session(sid):
    if not any(x["session_id"] == sid for x in database.list_sessions()):
        return jsonify(ok=False, error="session not found"), 404
    database.soft_delete_session(sid)
    database.log_audit("SESSION_DELETED", f"by {session['user']}", sid)    # the delete itself is recorded
    return jsonify(ok=True)


@app.get("/evidence/<path:name>")
@login_required("proctor", "admin")
def evidence(name):
    if not name.lower().endswith(tuple(config.EVIDENCE_EXTENSIONS)):
        return "Not found", 404
    return send_from_directory(config.EVIDENCE_DIR, name)    # blocks ../ tricks automatically


if __name__ == "__main__":
    try:
        database.init_db()
    except Exception as e:
        print("\nMySQL is not reachable:", e)
        print("Start it with:  docker compose up -d   (then run again)\n")
        sys.exit(1)
    if config.FRESH_START:
        database.reset_trial_data()
        print("Fresh start: old trial sessions, events and evidence images were deleted.")
    kafka_bus.init_kafka()
    print("Kafka:", "connected" if kafka_bus.status["connected"] else "NOT connected (direct mode)")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
