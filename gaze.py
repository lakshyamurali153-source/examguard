"""Improved look-away detection.

WHY THE OLD ONE FAILED
1. It compared the nose to the face centre in *whole-image* units, so a small/far face never reached 0.12.
2. It only looked at head turning left/right, never up/down or the eyes.
3. One bad frame reset the timer, so events almost never formed.

WHAT THIS DOES
- Measures three ratios from MediaPipe landmarks, each relative to the FACE size (so distance doesn't matter):
    yaw   = head left/right     pitch = head up/down     gaze = eyes left/right (iris position)
- Calibrates: the first ~3 s of the session = "this person looking straight". Later frames are
  compared with that personal baseline.
- Smooths the last few frames so jitter does not trigger it.
"""
from collections import deque
from dataclasses import dataclass

import config

# MediaPipe FaceMesh landmark numbers
NOSE, CHEEK_A, CHEEK_B, FOREHEAD, CHIN = 1, 234, 454, 10, 152
R_IRIS, R_OUTER, R_INNER = 468, 33, 133
L_IRIS, L_INNER, L_OUTER = 473, 362, 263


@dataclass
class Pose:
    yaw: float
    pitch: float
    gaze: float


def _ratio(value, start, end):
    """Where 'value' sits between 'start' and 'end': 0 = at start, 1 = at end, 0.5 = middle."""
    span = end - start
    if abs(span) < 1e-6:
        return 0.5
    return (value - start) / span


def measure(lm):
    """lm = list of landmarks with .x and .y (0..1)."""
    yaw = _ratio(lm[NOSE].x, lm[CHEEK_A].x, lm[CHEEK_B].x)
    pitch = _ratio(lm[NOSE].y, lm[FOREHEAD].y, lm[CHIN].y)
    right_eye = _ratio(lm[R_IRIS].x, lm[R_OUTER].x, lm[R_INNER].x)
    left_eye = _ratio(lm[L_IRIS].x, lm[L_INNER].x, lm[L_OUTER].x)
    return Pose(yaw, pitch, (right_eye + left_eye) / 2)


def _mean(poses):
    n = len(poses)
    return Pose(sum(p.yaw for p in poses) / n,
                sum(p.pitch for p in poses) / n,
                sum(p.gaze for p in poses) / n)


class LookAwayDetector:
    def __init__(self):
        self.reset()

    def reset(self):
        self.samples = []
        self.base = None
        self.recent = deque(maxlen=config.SMOOTH_FRAMES)

    @property
    def calibrating(self):
        return self.base is None

    def update(self, pose):
        """Returns (looking_away, strength, info).
        strength 1.0 = exactly at the limit, 2.0 = twice the limit."""
        if self.base is None:
            self.samples.append(pose)
            if len(self.samples) >= config.CALIBRATION_FRAMES:
                self.base = _mean(self.samples)
            return False, 0.0, {}

        self.recent.append(pose)
        avg = _mean(list(self.recent))
        yaw_dev = abs(avg.yaw - self.base.yaw)
        pitch_dev = abs(avg.pitch - self.base.pitch)
        gaze_dev = abs(avg.gaze - self.base.gaze)
        strength = max(yaw_dev / config.YAW_LIMIT,
                       pitch_dev / config.PITCH_LIMIT,
                       gaze_dev / config.GAZE_LIMIT)
        info = {"yaw": round(yaw_dev, 3), "pitch": round(pitch_dev, 3), "gaze": round(gaze_dev, 3)}
        return strength > 1.0, strength, info
