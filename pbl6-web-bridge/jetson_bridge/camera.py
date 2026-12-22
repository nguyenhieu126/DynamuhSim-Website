"""Latest-only, on-demand camera preview worker. ROS callbacks never perform frame encoding.

Only the network preview is affected here: the raw /camera topics used by SLAM, perception
and obstacle avoidance are never throttled, resized or re-encoded by this module.
"""
import os
import struct
import threading
import time

# Preview defaults per network profile (PBL6_NETWORK_PROFILE). Explicit PBL6_CAMERA_* wins.
# NORMAL encodes slightly above the backend relay rate (5 FPS) so the relay never waits.
PROFILES = {
    "NORMAL": {"fps": 6.0, "width": 480, "height": 360, "quality": 70},
    "LOW_BANDWIDTH": {"fps": 3.0, "width": 320, "height": 240, "quality": 55},
}
PROFILES["AUTO"] = PROFILES["NORMAL"]  # AUTO adapts at the backend relay (frame rate), not here.


def preview_settings(env=None):
    env = os.environ if env is None else env
    profile = str(env.get("PBL6_NETWORK_PROFILE", "NORMAL") or "NORMAL").strip().upper()
    if profile not in PROFILES:
        raise ValueError("PBL6_NETWORK_PROFILE must be NORMAL, LOW_BANDWIDTH or AUTO")
    base = dict(PROFILES[profile])

    def pick(name, key, cast):
        raw = env.get(name)
        return cast(raw) if raw not in (None, "") else base[key]

    out = {
        "profile": profile,
        "fps": pick("PBL6_CAMERA_FPS", "fps", float),
        "width": pick("PBL6_CAMERA_MAX_WIDTH", "width", int),
        "height": pick("PBL6_CAMERA_MAX_HEIGHT", "height", int),
        "quality": pick("PBL6_CAMERA_JPEG_QUALITY", "quality", int),
        # A channel is encoded only while a consumer read it within this window.
        "idle_s": float(env.get("PBL6_CAMERA_IDLE_S") or 3.0),
    }
    if not 1 <= out["fps"] <= 30:
        raise ValueError("PBL6_CAMERA_FPS must be between 1 and 30")
    if not (64 <= out["width"] <= 1920 and 48 <= out["height"] <= 1080):
        raise ValueError("PBL6_CAMERA_MAX_WIDTH/HEIGHT out of range")
    if not 20 <= out["quality"] <= 95:
        raise ValueError("PBL6_CAMERA_JPEG_QUALITY must be between 20 and 95")
    if not 0.5 <= out["idle_s"] <= 60:
        raise ValueError("PBL6_CAMERA_IDLE_S must be between 0.5 and 60")
    return out


def peek_stamp(raw):
    """Read std_msgs/Header.stamp from a serialized sensor_msgs/Image (CDR) without deserializing.

    Layout: 4-byte encapsulation header, then int32 sec, uint32 nanosec. Returns None if unknown.
    """
    if len(raw) < 12 or raw[0] != 0:
        return None
    if raw[1] == 1:
        sec, nanosec = struct.unpack_from("<iI", raw, 4)
    elif raw[1] == 0:
        sec, nanosec = struct.unpack_from(">iI", raw, 4)
    else:
        return None
    if nanosec >= 1_000_000_000:
        return None
    return _Stamp(sec, nanosec)


class _Stamp:
    __slots__ = ("sec", "nanosec")

    def __init__(self, sec, nanosec):
        self.sec, self.nanosec = sec, nanosec


class CameraFrames:
    def __init__(self, cache, encoder=None, fps=None, settings=None, clock=time.monotonic):
        cfg = dict(settings or preview_settings())
        if fps is not None:
            cfg["fps"] = float(fps)
        if not 1 <= cfg["fps"] <= 30:
            raise ValueError("PBL6_CAMERA_FPS must be between 1 and 30")
        self.settings = cfg
        self.period = 1 / cfg["fps"]
        self.cache = cache
        self.clock = clock
        self.encode = encoder or (lambda msg, key: encode_image(msg, key, cfg["width"], cfg["height"], cfg["quality"]))
        self.lock = threading.Lock()
        self.pending, self.frames = {}, {}
        self.parked = {}  # channel -> newest raw frame seen while nobody was watching (reference only)
        self.wanted = {}  # channel -> monotonic time of the last read
        self.stats = {"encoded": 0, "idle_skipped": 0, "overwritten": 0, "errors": 0, "bytes": 0}
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="pbl6-camera")

    def start(self):
        self.thread.start()

    def _offer(self, key, msg):
        with self.lock:
            if key in self.pending:
                self.stats["overwritten"] += 1
            self.pending[key] = msg  # overwrite, never append

    def submit(self, key, msg):
        if isinstance(msg, (bytes, bytearray)):
            if not 0 < len(msg) <= 8_500_000:
                self.cache.invalidate(key, 'Camera image exceeds preview bounds')
                return
            self._offer(key, msg)
            return
        if not 0 < msg.width <= 1920 or not 0 < msg.height <= 1080 or len(msg.data) > 8_000_000:
            self.cache.invalidate(key, 'Camera image exceeds preview bounds')
            return
        self._offer(key, msg)

    def is_wanted(self, key):
        with self.lock:
            last = self.wanted.get(key)
        return last is not None and self.clock() - last <= self.settings["idle_s"]

    def _idle_health(self, key, msg):
        """No viewer: keep source health honest without paying for deserialize + JPEG encode."""
        stamp = peek_stamp(msg) if isinstance(msg, (bytes, bytearray)) else msg.header.stamp
        if stamp is None:
            raise ValueError('Unreadable image header')
        self.cache.store(key, True, stamp)
        with self.cache.lock:
            self.cache.discovery[key] = ''
        with self.lock:
            self.stats["idle_skipped"] += 1
            self.parked[key] = msg

    def run(self):
        deserialize = None
        image_cls = None
        while not self.stopped.is_set():
            started = time.monotonic()
            with self.lock:
                pending, self.pending = self.pending, {}
            for key, msg in pending.items():
                try:
                    if not self.is_wanted(key):
                        self._idle_health(key, msg)
                        continue
                    if isinstance(msg, (bytes, bytearray)):
                        if deserialize is None:
                            from rclpy.serialization import deserialize_message
                            from sensor_msgs.msg import Image
                            deserialize, image_cls = deserialize_message, Image
                        msg = deserialize(msg, image_cls)
                        if not 0 < msg.width <= 1920 or not 0 < msg.height <= 1080 or len(msg.data) > 8_000_000:
                            self.cache.invalidate(key, 'Camera image exceeds preview bounds')
                            continue
                    jpeg = self.encode(msg, key)
                    if not jpeg or len(jpeg) > 2_000_000:
                        raise ValueError('Invalid preview size')
                    self.cache.store(key, True, msg.header.stamp)
                    with self.cache.lock:
                        self.cache.discovery[key] = ''
                    with self.lock:
                        self.frames[key] = (jpeg, time.monotonic())
                        self.stats["encoded"] += 1
                        self.stats["bytes"] += len(jpeg)
                except Exception as error:
                    with self.lock:
                        self.stats["errors"] += 1
                    self.cache.invalidate(key, f'Preview unavailable: {type(error).__name__}')
            self.stopped.wait(max(0, self.period - (time.monotonic() - started)))

    def read(self, key):
        with self.lock:
            now = self.clock()
            last = self.wanted.get(key)
            if (last is None or now - last > self.settings["idle_s"]) and key not in self.pending and key in self.parked:
                self.pending[key] = self.parked.pop(key)  # first viewer: encode the newest frame right away
            self.wanted[key] = now  # demand signal: (re)start encoding this channel
        # Check source freshness too; encoding an old frame does not make it new.
        if not self.cache.is_fresh(key):
            return None
        with self.lock:
            entry = self.frames.get(key)
            return entry[0] if entry and time.monotonic()-entry[1] <= 3.0 else None

    def read_wait(self, key, timeout=.6):
        """For consumers slower than idle_s (ThingsBoard thumbnails): wait for the on-demand encode."""
        deadline = time.monotonic() + timeout
        data = self.read(key)
        while data is None and self.cache.is_fresh(key) and time.monotonic() < deadline:
            if self.stopped.wait(.05):
                break
            data = self.read(key)
        return data

    def metrics(self):
        with self.lock:
            now = self.clock()
            return {**self.stats, "settings": dict(self.settings),
                    "active": sorted(k for k, t in self.wanted.items() if now - t <= self.settings["idle_s"])}

    def close(self):
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        with self.lock:
            self.pending.clear()
            self.parked.clear()
            self.frames.clear()


def encode_image(msg, key, max_width=480, max_height=360, quality=70):
    # Optional native dependencies; missing packages degrade only camera preview.
    import cv2
    import numpy as np
    if len(msg.data) != msg.height*msg.step:
        raise ValueError('Image stride/data mismatch')
    raw = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.step)
    ratio = min(1., max_width/msg.width, max_height/msg.height)
    target_size = (round(msg.width*ratio), round(msg.height*ratio)) if ratio < 1 else None
    if key == 'rgb' and msg.encoding in ('rgb8', 'bgr8'):
        if msg.step < msg.width*3:
            raise ValueError('Invalid color stride')
        image = raw[:, :msg.width*3].reshape(msg.height, msg.width, 3)
        if target_size is not None:
            image = cv2.resize(image, target_size, interpolation=cv2.INTER_AREA)
        if msg.encoding == 'rgb8':
            image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    elif key == 'depth' and msg.encoding in ('16UC1', 'mono16'):
        if msg.step < msg.width*2:
            raise ValueError('Invalid depth stride')
        dtype = '>u2' if msg.is_bigendian else '<u2'
        depth = np.ascontiguousarray(raw[:, :msg.width*2]).view(dtype).reshape(msg.height, msg.width)
        if target_size is not None:
            depth = cv2.resize(depth, target_size, interpolation=cv2.INTER_NEAREST)
        # RealSense Z16: millimetres; fixed 0..5 m visual range, not inferred distance.
        scaled = cv2.convertScaleAbs(depth, alpha=255.0 / 5000.0)
        image = cv2.applyColorMap(scaled, cv2.COLORMAP_TURBO)
        image[depth == 0] = 0
    else:
        raise ValueError('Unsupported raw image encoding')
    ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise ValueError('JPEG encoding failed')
    return encoded.tobytes()
