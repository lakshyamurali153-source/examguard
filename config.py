"""All settings in ONE place. Change a number here, not inside the logic."""
import os
import secrets
from pathlib import Path

BASE = Path(__file__).resolve().parent
EVIDENCE_DIR = BASE / "evidence"
EVIDENCE_DIR.mkdir(exist_ok=True)

# ---------- MySQL (docker-compose.yml starts this for you) ----------
MYSQL = dict(
    host=os.getenv("MYSQL_HOST", "127.0.0.1"),
    port=int(os.getenv("MYSQL_PORT", "3307")),
    user=os.getenv("MYSQL_USER", "root"),
    password=os.getenv("MYSQL_PASSWORD", "examguard123"),
    database=os.getenv("MYSQL_DB", "examguard"),
)

# ---------- Kafka ----------
KAFKA_SERVER = os.getenv("KAFKA_SERVER", "localhost:9092")
KAFKA_TOPIC = "examguard.events"
KAFKA_GROUP = "examguard-normaliser"

# ---------- Camera / detection ----------
CAMERA_INDEX = 0
PHONE_MODEL = os.getenv("YOLO_MODEL", "yolov8n.pt")
PHONE_CONFIDENCE = 0.45
PHONE_EVERY_N_FRAMES = 4      # run YOLO on every 4th frame (saves CPU)

EVENT_SECONDS = 2.0           # condition must last this long to become an alert
GRACE_SECONDS = 0.7           # a short flicker (< 0.7 s) does NOT end an event

# ---------- Look-away (see gaze.py). Values are fractions, tune with the on-screen numbers ----------
CALIBRATION_FRAMES = 45       # ~3 seconds of looking straight at the screen
SMOOTH_FRAMES = 6             # average the last 6 frames to remove jitter
YAW_LIMIT = 0.10              # head turned left/right
PITCH_LIMIT = 0.08            # head tilted up/down
GAZE_LIMIT = 0.12             # eyes moved sideways
DEBUG_OVERLAY = True          # draw the live numbers on the video

# ---------- Team 3 normalisation rules ----------
EVENT_SOURCE = {              # which source may send which event type
    "FACE_MISSING": "LIVE_CAMERA",
    "MULTIPLE_FACES": "LIVE_CAMERA",
    "LOOKING_AWAY": "LIVE_CAMERA",
    "PHONE_DETECTED": "LIVE_CAMERA",
    "TAB_SWITCH": "BROWSER",
    "WINDOW_FOCUS_LOSS": "BROWSER",
    "FULLSCREEN_EXIT": "BROWSER",
}
EVENT_TYPES = set(EVENT_SOURCE)
MIN_DURATION = {              # events shorter than this are noise -> rejected
    "FACE_MISSING": 2.0, "MULTIPLE_FACES": 2.0, "LOOKING_AWAY": 2.0, "PHONE_DETECTED": 2.0,
    "TAB_SWITCH": 0.3, "WINDOW_FOCUS_LOSS": 1.0, "FULLSCREEN_EXIT": 0.5,
}
DEFAULT_CONFIDENCE = {        # used when the sender gives no confidence
    "FACE_MISSING": 0.90, "MULTIPLE_FACES": 0.90, "LOOKING_AWAY": 0.60, "PHONE_DETECTED": 0.60,
    "TAB_SWITCH": 1.0, "WINDOW_FOCUS_LOSS": 0.90, "FULLSCREEN_EXIT": 1.0,
}
CONFIRM_THRESHOLD = 0.85      # confidence >= this -> CONFIRMED, else UNCERTAIN
MERGE_GAP_SECONDS = 5.0       # same type closer than 5 s -> grouped into ONE event
FUTURE_TOLERANCE_SECONDS = 5.0
SESSION_TOLERANCE_SECONDS = 5.0
EVIDENCE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024

# ---------- Integrity score ----------
SCORING_VERSION = "weights-v1.0"
SCORE_WEIGHTS = {             # points removed per CONFIRMED event (UNCERTAIN counts half)
    "FACE_MISSING": 6, "MULTIPLE_FACES": 10, "LOOKING_AWAY": 3, "PHONE_DETECTED": 15,
    "TAB_SWITCH": 8, "WINDOW_FOCUS_LOSS": 4, "FULLSCREEN_EXIT": 5,
}
UNCERTAIN_FACTOR = 0.5
MAX_PER_RULE = 30             # one rule can never remove more than 30 points

# ---------- Login and roles ----------
# Random key = everyone is logged out when the server restarts (good for demos).
SECRET_KEY = os.getenv("EXAMGUARD_SECRET") or secrets.token_hex(32)
DEFAULT_USERS = [             # created once. CHANGE these passwords before any real use
    ("admin", "admin123", "admin"),
    ("proctor", "proctor123", "proctor"),
    ("student", "student123", "student"),
]

# ---------- Fresh start ----------
FRESH_START = True            # True = every time the server starts, delete old trial sessions,
                              # events, audit rows and evidence images. Set False for real exams.
