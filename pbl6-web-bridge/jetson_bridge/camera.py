"""Latest-only camera worker. ROS callbacks never perform frame encoding."""
import os
import threading
import time


class CameraFrames:
    def __init__(self, cache, encoder=None, fps=None):
        rate = float(fps if fps is not None else os.getenv("PBL6_CAMERA_FPS", "5"))
        if not 1 <= rate <= 30:
            raise ValueError("PBL6_CAMERA_FPS must be between 1 and 30")
        # Accept older 15/30 FPS deployments, but bound JPEG work for preview.
        self.period = 1 / min(rate, 5)
        self.cache = cache
        self.encode = encoder or encode_image
        self.lock = threading.Lock()
        self.pending, self.frames = {}, {}
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def submit(self, key, msg):
        if isinstance(msg, (bytes, bytearray)):
            if not 0 < len(msg) <= 8_500_000:
                self.cache.invalidate(key, 'Camera image exceeds preview bounds')
                return
            with self.lock:
                self.pending[key] = msg  # overwrite, never append
            return
        if not 0 < msg.width <= 1920 or not 0 < msg.height <= 1080 or len(msg.data) > 8_000_000:
            self.cache.invalidate(key, 'Camera image exceeds preview bounds')
            return
        with self.lock:
            self.pending[key] = msg  # overwrite, never append

    def run(self):
        deserialize = None
        image_cls = None
        while not self.stopped.is_set():
            started = time.monotonic()
            with self.lock:
                pending, self.pending = self.pending, {}
            for key, msg in pending.items():
                try:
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
                except Exception as error:
                    self.cache.invalidate(key, f'Preview unavailable: {type(error).__name__}')
            self.stopped.wait(max(0, self.period - (time.monotonic() - started)))

    def read(self, key):
        # Check source freshness too; encoding an old frame does not make it new.
        if not self.cache.is_fresh(key):
            return None
        with self.lock:
            entry = self.frames.get(key)
            return entry[0] if entry and time.monotonic()-entry[1] <= 1.0 else None

    def close(self):
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        with self.lock:
            self.pending.clear()
            self.frames.clear()


def encode_image(msg, key):
    # Optional native dependencies; missing packages degrade only camera preview.
    import cv2
    import numpy as np
    if len(msg.data) != msg.height*msg.step:
        raise ValueError('Image stride/data mismatch')
    raw = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.step)
    # This resize affects only the Web preview, never the original ROS image.
    max_width, max_height = (416, 312) if key == "rgb" else (320, 240)
    ratio = min(1., max_width/msg.width, max_height/msg.height)
    target_size = (max(1, round(msg.width*ratio)), max(1, round(msg.height*ratio))) if ratio < 1 else None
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
    ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 60])
    if not ok:
        raise ValueError('JPEG encoding failed')
    return encoded.tobytes()
