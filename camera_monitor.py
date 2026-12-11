"""Camera thread: reads webcam, detects problems, hands finished events to Kafka."""
import threading
import time
import uuid

import cv2
import mediapipe as mp
from ultralytics import YOLO

import config
import gaze
import kafka_bus
import normaliser
from tracker import ConditionTracker

CAMERA_KINDS = ["FACE_MISSING", "MULTIPLE_FACES", "LOOKING_AWAY", "PHONE_DETECTED"]


class CameraMonitor:
    def __init__(self):
        self.running = False
        self.session_id = None
        self.error = None
        self.faces = 0
        self.calibrating = False
        self.latest = None
        self.lock = threading.Lock()
        self.thread = None
        self.look = gaze.LookAwayDetector()
        self.trackers = {}

    # ----- controls -----
    def start(self, session_id):
        if self.running:
            return
        self.session_id = session_id
        self.error = None
        self.look.reset()
        self.trackers = {k: ConditionTracker(k, config.EVENT_SECONDS, config.GRACE_SECONDS)
                         for k in CAMERA_KINDS}
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=8)
        with self.lock:
            self.latest = None

    def recalibrate(self):
        self.look.reset()

    def active_alerts(self):
        now = normaliser.utcnow()
        return [{"event_type": k, "since_seconds": round((now - t.start).total_seconds(), 1)}
                for k, t in self.trackers.items() if t.alerted and t.start]

    # ----- helpers -----
    def _save_snapshot(self, kind, frame):
        name = f"{kind.lower()}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.jpg"
        cv2.imwrite(str(config.EVIDENCE_DIR / name), frame)
        return f"evidence/{name}"

    def _emit(self, kind, data):
        raw = {
            "event_id": str(uuid.uuid4()),
            "session_id": self.session_id,
            "event_type": kind,
            "started_at": normaliser.to_iso(data["start"]),
            "ended_at": normaliser.to_iso(data["end"]),
            "duration_seconds": data["duration"],
            "confidence": data["confidence"],
            "source": "LIVE_CAMERA",
            "evidence_path": data["evidence"],
        }
        # separate thread so a slow Kafka never freezes the video
        threading.Thread(target=kafka_bus.publish, args=(raw,), daemon=True).start()

    def _track(self, kind, present, now, frame, conf=None):
        t = self.trackers[kind]
        signal, data = t.update(present, now, conf)
        if signal == "ALERT":
            t.evidence = self._save_snapshot(kind, frame)
        elif signal == "CLOSE":
            self._emit(kind, data)

    # ----- main loop -----
    def _loop(self):
        cap = cv2.VideoCapture(config.CAMERA_INDEX)
        if not cap.isOpened():
            self.error = "Camera could not be opened (check CAMERA_INDEX in config.py)"
            self.running = False
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 540)

        face_mesh = mp.solutions.face_mesh.FaceMesh(
            max_num_faces=3, refine_landmarks=True,
            min_detection_confidence=0.5, min_tracking_confidence=0.5)
        try:
            model = YOLO(config.PHONE_MODEL)
        except Exception as e:
            print("YOLO unavailable, phone detection off:", e)
            model = None

        frame_no, phone_boxes = 0, []
        while self.running:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.1)
                continue
            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            now = normaliser.utcnow()

            faces = face_mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).multi_face_landmarks or []
            self.faces = len(faces)
            for f in faces:
                xs, ys = [p.x for p in f.landmark], [p.y for p in f.landmark]
                colour = (0, 220, 0) if len(faces) == 1 else (0, 0, 255)
                cv2.rectangle(frame, (int(min(xs) * w), int(min(ys) * h)),
                              (int(max(xs) * w), int(max(ys) * h)), colour, 2)

            away, strength, info = False, 0.0, {}
            if len(faces) == 1:
                away, strength, info = self.look.update(gaze.measure(faces[0].landmark))
            self.calibrating = self.look.calibrating
            away_conf = min(0.99, 0.6 + 0.4 * (strength - 1)) if away else None

            # phone: run YOLO only every few frames, reuse the last result in between
            if model is not None and frame_no % config.PHONE_EVERY_N_FRAMES == 0:
                phone_boxes = []
                try:
                    pred = model.predict(frame, imgsz=640, conf=config.PHONE_CONFIDENCE,
                                         classes=[67], verbose=False)
                    for b in pred[0].boxes:
                        phone_boxes.append((list(map(int, b.xyxy[0].tolist())), float(b.conf[0])))
                except Exception as e:
                    print("YOLO error:", e)
            frame_no += 1
            for (x1, y1, x2, y2), c in phone_boxes:
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 165, 255), 2)
                cv2.putText(frame, f"PHONE {c:.2f}", (x1, max(20, y1 - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2)
            phone_conf = max((c for _, c in phone_boxes), default=None)

            self._track("FACE_MISSING", len(faces) == 0, now, frame)
            self._track("MULTIPLE_FACES", len(faces) > 1, now, frame)
            self._track("LOOKING_AWAY", away, now, frame, away_conf)
            self._track("PHONE_DETECTED", bool(phone_boxes), now, frame, phone_conf)

            label = f"ExamGuard LIVE | Faces: {len(faces)}"
            if self.calibrating:
                label = "CALIBRATING - look straight at the screen"
            elif config.DEBUG_OVERLAY and info:
                label += f" | away x{strength:.2f} yaw {info['yaw']} pitch {info['pitch']} eyes {info['gaze']}"
            cv2.putText(frame, label, (15, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
            with self.lock:
                self.latest = frame
            time.sleep(0.01)

        # monitoring stopped: close any event that is still open
        for kind, t in self.trackers.items():
            data = t.flush()
            if data:
                self._emit(kind, data)
        face_mesh.close()
        cap.release()

    def frames(self):
        """Used by the /video route (MJPEG stream)."""
        while True:
            with self.lock:
                frame = None if self.latest is None else self.latest.copy()
            if frame is None:
                time.sleep(0.1)
                continue
            ok, buf = cv2.imencode(".jpg", frame)
            if ok:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n"
            time.sleep(0.04)
