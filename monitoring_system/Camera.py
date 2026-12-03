import threading
import time

from App_Log import log
from Config import (
    CAMERA_BLACK_BRIGHTEST,
    CAMERA_BLACK_MEAN,
    CAMERA_FRAME_WIDTH,
    CAMERA_INDEX,
    CAMERA_WARMUP_SECONDS,
    FACE_SCORE_THRESHOLD,
    MOTION_PAIRS_FOR_PRESENT,
    MOTION_PERCENT,
    MOTION_PIXEL_DELTA,
    PRESENCE_CHECK_FRAMES,
    PRESENCE_CHECK_INTERVAL,
    YUNET_MODEL_PATH,
)

'''
the camera side of work mode: is the camera usable, and is a person sitting in front of it.
Frames only ever live in memory: nothing is saved, shown, or sent anywhere.

  - check_camera_ready(): at work mode start, and while waiting for a camera problem to be fixed.
    Returns OK, or NO_CAMERA (unplugged / unreachable / busy in another app) or COVERED (frames are
    black: the lens cover is on).
  - detect_presence(): step 3 of the inactivity check. Looks at up to PRESENCE_CHECK_FRAMES frames,
    one per PRESENCE_CHECK_INTERVAL, and stops as soon as someone shows up: PRESENT, or ABSENT after
    all of them (or NO_CAMERA / COVERED). "Someone" is a face, or motion: with nobody there, frames a
    second apart are identical apart from camera noise; a person turned toward the other monitor (face
    in profile, which YuNet can miss) still moves a little.

Faces are found with OpenCV's YuNet (models/face_detection_yunet_2023mar.onnx): a few milliseconds per
320px frame. The camera is opened with DirectShow -- Media Foundation (OpenCV's default) can take ~10s
per frame on some webcams -- and released after every check, so its light is only on while checking.
Frames are read continuously while checking (read() waits for each new frame), so every frame looked at
is live rather than one that sat in the driver's queue. A full 10-frame check measured ~1.5 CPU-seconds;
one that finds you on the first frame is ~2-3 seconds total, mostly opening the camera.
OpenCV is imported on first use only (~40MB), so the tracker doesn't pay for it until work mode needs it.
'''

OK = "ok"
PRESENT = "present"
ABSENT = "absent"
NO_CAMERA = "no_camera"
COVERED = "covered"

PROBLEM_TEXT = {
    NO_CAMERA: "The camera isn't connected, or another app is using it.",
    COVERED: "The camera only sees black: the lens cover is probably on.",
}

_camera_lock = threading.Lock()  # one check at a time; the camera can't be opened twice anyway
_detector = None


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        log("WARNING: opencv-python isn't installed, so the camera can't be used (pip install opencv-python).")
        return None


def _open(cv2):
    cap = cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None
    return cap


def _small(cv2, frame):
    height, width = frame.shape[:2]
    if width <= CAMERA_FRAME_WIDTH:
        return frame
    return cv2.resize(frame, (CAMERA_FRAME_WIDTH, max(1, round(height * CAMERA_FRAME_WIDTH / width))),
                      interpolation=cv2.INTER_AREA)


def _read(cv2, cap):
    ok, frame = cap.read()
    if not ok or frame is None:
        return None
    return _small(cv2, frame)


def _drain(cap, seconds):
    """Read (and throw away) frames for `seconds`. read() blocks until the camera's next frame (~33ms),
    so this paces itself -- unlike grab(), which on DirectShow returns instantly without a new frame
    and would just spin a CPU core. Keeps the driver's queue empty so the next read is a live frame.
    Returns False if the camera stops giving frames."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ok, _ = cap.read()
        if not ok:
            return False
    return True


def _warm_up(cap):
    """Throw away frames while auto-exposure settles (the first ones come out too bright or black)."""
    return _drain(cap, CAMERA_WARMUP_SECONDS)


def _gray(cv2, frame):
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def is_black(cv2, frame, gray=None):
    """True for a lens-cover frame: dark overall and no bright spots. A dim room still has a lit face
    or a lamp, so it doesn't count."""
    import numpy as np
    gray = _gray(cv2, frame) if gray is None else gray
    return float(gray.mean()) < CAMERA_BLACK_MEAN and float(np.percentile(gray, 99)) < CAMERA_BLACK_BRIGHTEST


def changed_percent(cv2, gray_a, gray_b):
    """% of pixels that changed by more than MOTION_PIXEL_DELTA between two grayscale frames. Blurred
    first (camera noise), and an overall brightness shift (auto-exposure, a cloud) is subtracted out."""
    import numpy as np
    a = cv2.GaussianBlur(gray_a, (5, 5), 0).astype(np.int16)
    b = cv2.GaussianBlur(gray_b, (5, 5), 0).astype(np.int16)
    diff = np.abs(a - b - int(round(float(a.mean()) - float(b.mean()))))
    return float((diff > MOTION_PIXEL_DELTA).mean()) * 100


def _face_detector(cv2):
    global _detector
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(YUNET_MODEL_PATH, "", (CAMERA_FRAME_WIDTH, CAMERA_FRAME_WIDTH),
                                              FACE_SCORE_THRESHOLD, 0.3, 20)
    return _detector


def _has_face(cv2, frame):
    detector = _face_detector(cv2)
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    _, faces = detector.detect(frame)
    return faces is not None and len(faces) > 0


def check_camera_ready():
    """OK, NO_CAMERA, or COVERED. Takes about 1-2 seconds."""
    cv2 = _cv2()
    if cv2 is None:
        return NO_CAMERA
    with _camera_lock:
        cap = _open(cv2)
        if cap is None:
            return NO_CAMERA
        try:
            if not _warm_up(cap):
                return NO_CAMERA
            frames = []
            for _ in range(3):
                frame = _read(cv2, cap)
                if frame is None or not _drain(cap, 0.15):
                    return NO_CAMERA
                frames.append(frame)
            return COVERED if all(is_black(cv2, f) for f in frames) else OK
        except cv2.error as e:
            log(f"WARNING: camera check failed: {e}")
            return NO_CAMERA
        finally:
            cap.release()


def detect_presence(frames=PRESENCE_CHECK_FRAMES, interval=PRESENCE_CHECK_INTERVAL):
    """PRESENT as soon as a face shows up (or motion in MOTION_PAIRS_FOR_PRESENT frame pairs); ABSENT
    if neither does in `frames` frames `interval` apart; COVERED if every frame was black; NO_CAMERA if
    it can't be opened or stops giving frames."""
    cv2 = _cv2()
    if cv2 is None:
        return NO_CAMERA
    with _camera_lock:
        cap = _open(cv2)
        if cap is None:
            return NO_CAMERA
        try:
            if not _warm_up(cap):
                return NO_CAMERA
            black = moving = 0
            previous = None
            for i in range(frames):
                frame = _read(cv2, cap)
                if frame is None:
                    return NO_CAMERA
                gray = _gray(cv2, frame)
                if is_black(cv2, frame, gray):
                    black += 1
                    previous = None
                else:
                    if _has_face(cv2, frame):
                        return PRESENT
                    if previous is not None and changed_percent(cv2, gray, previous) >= MOTION_PERCENT:
                        moving += 1
                        if moving >= MOTION_PAIRS_FOR_PRESENT:
                            return PRESENT
                    previous = gray
                if i < frames - 1 and not _drain(cap, interval):
                    return NO_CAMERA
            return COVERED if black == frames else ABSENT
        except cv2.error as e:
            log(f"WARNING: presence check failed: {e}")
            return NO_CAMERA
        finally:
            cap.release()


def _calibrate():
    """`python Camera.py`: prints each frame's best face score and motion, to tune FACE_SCORE_THRESHOLD /
    MOTION_PERCENT in Config.py. Run it once sitting normally (and looking at each monitor), once with
    nobody there. Only numbers are printed; frames are never saved or shown."""
    cv2 = _cv2()
    if cv2 is None:
        return
    print(f"camera check: {check_camera_ready()}")
    cap = _open(cv2)
    if cap is None:
        print("camera can't be opened")
        return
    try:
        _warm_up(cap)
        detector = cv2.FaceDetectorYN.create(YUNET_MODEL_PATH, "", (CAMERA_FRAME_WIDTH, CAMERA_FRAME_WIDTH), 0.1, 0.3, 20)
        previous = None
        print(f"threshold: face score >= {FACE_SCORE_THRESHOLD}, or motion >= {MOTION_PERCENT}% "
              f"in {MOTION_PAIRS_FOR_PRESENT} frame pairs")
        for i in range(PRESENCE_CHECK_FRAMES):
            frame = _read(cv2, cap)
            gray = _gray(cv2, frame)
            detector.setInputSize((frame.shape[1], frame.shape[0]))
            _, faces = detector.detect(frame)
            score = 0.0 if faces is None else float(faces[:, -1].max())
            motion = "" if previous is None else f"   motion {changed_percent(cv2, gray, previous):5.2f}%"
            print(f"frame {i + 1:2d}: face score {score:.2f}{motion}{'   (black)' if is_black(cv2, frame, gray) else ''}")
            previous = gray
            _drain(cap, PRESENCE_CHECK_INTERVAL)
    finally:
        cap.release()
    print(f"detect_presence(): {detect_presence()}")


if __name__ == "__main__":
    _calibrate()
