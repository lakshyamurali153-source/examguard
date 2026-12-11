# ExamGuard Live (Camera + Browser + Kafka + MySQL)

Flow: camera / browser -> **Kafka** topic `examguard.events` -> consumer -> **normaliser** (validate, de-duplicate, group, evidence check) -> **MySQL** -> dashboard.

## Run (Windows PowerShell)
```powershell
docker compose up -d                 # starts Kafka (9092) + MySQL (3307)
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest tests               # 45 unit tests, no database needed
python app.py                        # open http://127.0.0.1:5000
```
Wait ~15 s after `docker compose up` the first time.

## Logins and roles
Open http://127.0.0.1:5000 and sign in. Use TWO different browsers (or one normal + one private window): one for the student, one for the proctor.

| Username | Password | Role | Can do |
|---|---|---|---|
| student | student123 | student | exam page only: camera preview, questions, Begin / Submit |
| proctor | proctor123 | proctor | dashboard: live alerts, history, evidence, reports, export CSV |
| admin | admin123 | admin | everything the proctor can + soft-delete a session (written to audit_log) |

Change these passwords in `config.py` (`DEFAULT_USERS`) before any real use. Passwords are stored hashed.

**Student:** click **Begin exam**, look straight at the screen for 3 s (calibration), answer, click **Submit**.

## Fresh start
`FRESH_START = True` in `config.py` deletes old trial sessions, events, audit rows and evidence images every time the server starts. Set it to `False` for real exams.

## Files
| File | Job |
|---|---|
| config.py | every setting and threshold (+ default users, fresh start) |
| auth.py | password hashing + `@login_required(role)` |
| gaze.py | look-away (yaw, pitch, eyes + calibration) |
| tracker.py | one event per continuous problem |
| normaliser.py | Team 3 gatekeeper |
| kafka_bus.py | producer + consumer |
| database.py | MySQL tables and queries |
| scoring.py | integrity score and per-rule contribution |
| camera_monitor.py | webcam, MediaPipe, YOLO |
| static/browser_events.js | tab switch, focus loss, fullscreen exit |

## Tuning look-away
The video overlay shows `yaw / pitch / eyes` deviations. Look at the screen normally, then look away, and adjust
`YAW_LIMIT`, `PITCH_LIMIT`, `GAZE_LIMIT` in config.py. Press **Recalibrate** if you moved your seat.

## Show your mentor the real data
```powershell
docker exec -it examguard-mysql mysql -uroot -pexamguard123 examguard -e "SELECT event_type,status,duration_seconds,occurrences,evidence_status,kafka_partition,kafka_offset FROM events;"
```
Kafka messages: `docker exec -it examguard-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic examguard.events --from-beginning`

## Limits
Flags are for human review, not proof of misconduct. Look-away thresholds need tuning per webcam and room. Run only with informed consent.
