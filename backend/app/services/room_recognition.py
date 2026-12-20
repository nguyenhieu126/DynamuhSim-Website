"""Room-number recognition for one Jetson RGB capture.

Pipeline (validated earlier in a notebook and on Jetson):
  DBNet text detection (PP-OCRv4 mobile, ONNX Runtime, RapidOCR parameters)
  -> box filter -> padded crops + CLAHE -> TrOCR (microsoft/trocr-base-str, one batch)
  -> room-name filter -> conservative single-image conclusion.

Heavy dependencies (numpy, cv2, onnxruntime, torch, transformers) are imported lazily so
the backend runs without them; captures then end in status=error with a clear message.
The engine runs in a dedicated child process (SubprocessRunner) so a slow or stuck
inference can be killed by timeout without touching the FastAPI event loop.
"""
from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Protocol

logger = logging.getLogger(__name__)

DEFAULT_PATTERN = r"^E2\.[0-9]{3}$"
DET_MODEL = "ch_PP-OCRv4_det_infer.onnx"
REC_MODEL = "trocr-base-str"

# DBNet / RapidOCR parameters.
DET_LIMIT_SIDE = 736          # limit_type="min"
DET_MEAN = (0.485, 0.456, 0.406)
DET_STD = (0.229, 0.224, 0.225)
DET_THRESH = 0.3
DET_BOX_THRESH = 0.5
DET_UNCLIP_RATIO = 1.6
DET_MIN_SIZE = 3
DET_MAX_CANDIDATES = 1000
# Box filter and crop.
BOX_MIN_HEIGHT = 8
BOX_MIN_RATIO = 1.2
BOX_MAX_RATIO = 15
MAX_BOXES = 6
CROP_PAD_RATIO = 0.2
CROP_PAD_MIN = 4
CLAHE_CLIP = 2.5
CLAHE_TILE = (4, 4)
# TrOCR generation.
REC_MAX_NEW_TOKENS = 12


class OcrError(RuntimeError):
    """Recognition failed for this image."""


class OcrUnavailable(OcrError):
    """Dependencies or model files are missing; nothing is wrong with the image."""


class OcrTimeout(OcrError):
    pass


# ---------------------------------------------------------------------------
# Room-name filter (pure; unit tested against the contract table).
# ---------------------------------------------------------------------------
SEPARATORS = str.maketrans({",": ".", ":": ".", ";": ".", "-": ".", "_": ".", "·": "."})
# Position-aware confusions. Letter position: digit read instead of a letter.
LETTER_FIX = {"3": "E", "0": "O", "1": "I", "5": "S", "8": "B", "6": "G", "2": "Z", "4": "A"}
# Digit positions: letter read instead of a digit.
DIGIT_FIX = {"O": "0", "Q": "0", "D": "0", "U": "0", "I": "1", "L": "1", "J": "1", "T": "1",
             "Z": "2", "S": "5", "B": "8", "G": "6", "A": "4"}


@dataclass(frozen=True)
class RoomRead:
    room_id: str | None
    corrected: bool
    normalized: str
    reason: str


def clean_text(raw: str) -> str:
    text = "".join(str(raw).split()).upper().translate(SEPARATORS)
    return re.sub(r"[^A-Z0-9.]", "", text)


def _hamming(a: str, b: str) -> int:
    return sum(x != y for x, y in zip(a, b)) if len(a) == len(b) else max(len(a), len(b))


def normalize_room(raw: str, pattern: str = DEFAULT_PATTERN, allowed: Iterable[str] = ()) -> RoomRead:
    """Map one OCR string to a room id, or reject it.

    Re-inserting the dot only (TrOCR-STR often reads ``E2104``) still counts as an exact
    read; any character substitution or snapping to the allow-list marks ``corrected``.
    """
    text = clean_text(raw)
    regex = re.compile(pattern)
    allowed = tuple(allowed)

    def accept(candidate: str, corrected: bool, how: str) -> RoomRead:
        if allowed:
            if candidate in allowed:
                return RoomRead(candidate, corrected, text, how)
            near = [room for room in allowed if _hamming(room, candidate) == 1]
            if len(near) == 1:
                return RoomRead(near[0], True, text, "nearest_allowed")
            return RoomRead(None, False, text, "ambiguous_allowed" if near else "not_allowed")
        if regex.fullmatch(candidate):
            return RoomRead(candidate, corrected, text, how)
        return RoomRead(None, False, text, "pattern_mismatch")

    if text and regex.fullmatch(text):
        return accept(text, False, "exact")
    compact = text.replace(".", "")
    # Rebuild as <letter><digit>.<3 digits>; shorter/longer reads (E2.10, 109, EXIT) are rejected.
    if len(compact) != 5:
        return RoomRead(None, False, text, "shape")
    chars: list[str] = []
    corrected = False
    for index, char in enumerate(compact):
        if index == 0:
            if "A" <= char <= "Z":
                chars.append(char)
            elif char in LETTER_FIX:
                chars.append(LETTER_FIX[char])
                corrected = True
            else:
                return RoomRead(None, False, text, "shape")
        elif char.isdigit():
            chars.append(char)
        elif char in DIGIT_FIX:
            chars.append(DIGIT_FIX[char])
            corrected = True
        else:
            return RoomRead(None, False, text, "shape")
    candidate = f"{chars[0]}{chars[1]}.{''.join(chars[2:])}"
    return accept(candidate, corrected, "corrected" if corrected else "dot_inserted")


def canonical_expected(name: str | None, pattern: str = DEFAULT_PATTERN) -> str | None:
    if not name or not str(name).strip():
        return None
    read = normalize_room(name, pattern)
    return read.room_id if read.room_id and not read.corrected else clean_text(name) or None


@dataclass(frozen=True)
class Conclusion:
    result: str                 # recognized | uncertain | not_found
    room_id: str | None
    confidence: float | None
    match: str | None           # match | mismatch | no_expected | None (nothing to compare)


def analyze_reads(raw_reads: list[dict], *, pattern: str = DEFAULT_PATTERN, allowed: Iterable[str] = ()) -> list[dict]:
    """Attach the filter outcome to every OCR read; keeps raw text for diagnosis."""
    allowed = tuple(allowed)
    reads = []
    for raw in raw_reads:
        read = normalize_room(raw.get("text", ""), pattern, allowed)
        reads.append({**raw, "normalized": read.normalized, "room_id": read.room_id,
                      "corrected": read.corrected, "reason": read.reason})
    return reads


def conclude(reads: list[dict], expected_room: str | None, min_confidence: float,
             pattern: str = DEFAULT_PATTERN) -> Conclusion:
    """Single image, no multi-frame voting: stay conservative."""
    accepted = [read for read in reads if read.get("room_id")]
    expected = canonical_expected(expected_room, pattern)
    if not accepted:
        return Conclusion("not_found", None, None, "no_expected" if expected is None else None)
    rooms = {read["room_id"] for read in accepted}
    best = max(accepted, key=lambda read: (not read["corrected"], float(read.get("confidence") or 0)))
    if len(rooms) > 1:
        # Several different room ids in one frame: report the most confident, never "recognized".
        best = max(accepted, key=lambda read: float(read.get("confidence") or 0))
        result = "uncertain"
    elif not best["corrected"] and float(best.get("confidence") or 0) >= min_confidence:
        result = "recognized"
    else:
        result = "uncertain"
    room_id = best["room_id"]
    confidence = round(min(1.0, max(0.0, float(best.get("confidence") or 0))), 4)
    if expected is None:
        match = "no_expected"
    else:
        match = "match" if room_id == expected else "mismatch"
    return Conclusion(result, room_id, confidence, match)


# ---------------------------------------------------------------------------
# Engine: DBNet (onnxruntime) + TrOCR (transformers). Imports are lazy.
# ---------------------------------------------------------------------------
class RecognitionEngine(Protocol):
    version: str

    def load(self) -> None: ...
    def run(self, image_path: Path) -> dict: ...


def _import_stack():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as error:
        raise OcrUnavailable(
            f"OCR dependencies are not installed ({error.name or error}). "
            "Install backend/requirements-ocr.txt or build the backend image with INSTALL_OCR=true."
        ) from None


def _torch_too_old(torch) -> bool:
    parts = re.findall(r"\d+", torch.__version__.split("+")[0])[:2]
    return tuple(int(part) for part in parts) < (2, 6)


class RoomOcrEngine:
    def __init__(self, model_dir: Path | str, device: str = "auto"):
        self.model_dir = Path(model_dir)
        self.device_setting = device
        self.version = "unloaded"
        self._loaded = False

    def check_files(self) -> tuple[Path, Path]:
        det = self.model_dir / DET_MODEL
        rec = self.model_dir / REC_MODEL
        missing = [name for name, ok in ((DET_MODEL, det.is_file()), (f"{REC_MODEL}/config.json", (rec / "config.json").is_file()))
                   if not ok]
        if not missing and not any((rec / name).is_file() for name in ("model.safetensors", "pytorch_model.bin")):
            missing.append(f"{REC_MODEL}/model.safetensors|pytorch_model.bin")
        if missing:
            raise OcrUnavailable("OCR model files are missing in PBL6_ROOM_OCR_MODEL_DIR: " + ", ".join(missing))
        return det, rec

    def load(self) -> None:
        if self._loaded:
            return
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        _import_stack()
        det_path, rec_path = self.check_files()
        import cv2
        import numpy as np
        import onnxruntime as ort
        import torch
        from transformers import TrOCRProcessor, VisionEncoderDecoderModel

        has_safetensors = (rec_path / "model.safetensors").is_file()
        if not has_safetensors and _torch_too_old(torch):
            raise OcrUnavailable(
                f"torch {torch.__version__} < 2.6 cannot load pytorch_model.bin with current transformers. "
                "Convert once: python -m app.services.room_recognition convert-safetensors")
        use_cuda = self.device_setting != "cpu" and torch.cuda.is_available()
        if self.device_setting == "cuda" and not use_cuda:
            raise OcrUnavailable("PBL6_ROOM_OCR_DEVICE=cuda but CUDA is not available.")
        providers = ["CPUExecutionProvider"]
        if use_cuda and "CUDAExecutionProvider" in ort.get_available_providers():
            providers.insert(0, "CUDAExecutionProvider")
        self._cv2, self._np, self._torch = cv2, np, torch
        self._det = ort.InferenceSession(str(det_path), providers=providers)
        self._det_input = self._det.get_inputs()[0].name
        self._device = torch.device("cuda" if use_cuda else "cpu")
        self._dtype = torch.float16 if use_cuda else torch.float32
        self._processor = TrOCRProcessor.from_pretrained(str(rec_path), local_files_only=True, use_fast=False)
        model = VisionEncoderDecoderModel.from_pretrained(
            str(rec_path), local_files_only=True, use_safetensors=has_safetensors)
        self._model = model.to(self._device, dtype=self._dtype).eval()
        self._clahe = cv2.createCLAHE(clipLimit=CLAHE_CLIP, tileGridSize=CLAHE_TILE)
        precision = "fp16" if use_cuda else "fp32"
        self.version = f"ppocrv4-det-onnx+{REC_MODEL}/{self._device.type}-{precision}"
        self._loaded = True

    # -- detection --------------------------------------------------------
    def _det_preprocess(self, image):
        cv2, np = self._cv2, self._np
        h, w = image.shape[:2]
        ratio = DET_LIMIT_SIDE / min(h, w) if min(h, w) < DET_LIMIT_SIDE else 1.0
        rh = max(int(round(int(h * ratio) / 32) * 32), 32)
        rw = max(int(round(int(w * ratio) / 32) * 32), 32)
        resized = cv2.resize(image, (rw, rh))
        data = resized.astype(np.float32) / 255.0
        data = (data - np.array(DET_MEAN, np.float32)) / np.array(DET_STD, np.float32)
        return data.transpose(2, 0, 1)[None].astype(np.float32)

    def _mini_box(self, contour):
        cv2, np = self._cv2, self._np
        rect = cv2.minAreaRect(contour)
        points = sorted(cv2.boxPoints(rect).tolist(), key=lambda p: p[0])
        i1, i4 = (0, 1) if points[1][1] > points[0][1] else (1, 0)
        i2, i3 = (2, 3) if points[3][1] > points[2][1] else (3, 2)
        box = np.array([points[i1], points[i2], points[i3], points[i4]], dtype=np.float32)
        return box, min(rect[1])

    def _box_score(self, pred, box):
        cv2, np = self._cv2, self._np
        h, w = pred.shape
        xmin = int(np.clip(np.floor(box[:, 0].min()), 0, w - 1))
        xmax = int(np.clip(np.ceil(box[:, 0].max()), 0, w - 1))
        ymin = int(np.clip(np.floor(box[:, 1].min()), 0, h - 1))
        ymax = int(np.clip(np.ceil(box[:, 1].max()), 0, h - 1))
        mask = np.zeros((ymax - ymin + 1, xmax - xmin + 1), dtype=np.uint8)
        shifted = box.copy()
        shifted[:, 0] -= xmin
        shifted[:, 1] -= ymin
        cv2.fillPoly(mask, shifted.reshape(1, -1, 2).astype(np.int32), 1)
        return float(cv2.mean(pred[ymin:ymax + 1, xmin:xmax + 1], mask)[0])

    def _unclip(self, box):
        cv2 = self._cv2
        (cx, cy), (w, h), angle = cv2.minAreaRect(box)
        perimeter = 2 * (w + h)
        if perimeter <= 0:
            return None
        d = w * h * DET_UNCLIP_RATIO / perimeter
        return cv2.boxPoints(((cx, cy), (w + 2 * d, h + 2 * d), angle))

    def detect(self, image) -> list[tuple[list[list[int]], float]]:
        cv2, np = self._cv2, self._np
        src_h, src_w = image.shape[:2]
        pred = self._det.run(None, {self._det_input: self._det_preprocess(image)})[0][0, 0]
        pred_h, pred_w = pred.shape
        bitmap = cv2.dilate((pred > DET_THRESH).astype(np.uint8), np.ones((2, 2), np.uint8))
        contours, _ = cv2.findContours(bitmap * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for contour in contours[:DET_MAX_CANDIDATES]:
            box, short_side = self._mini_box(contour)
            if short_side < DET_MIN_SIZE:
                continue
            score = self._box_score(pred, box)
            if score < DET_BOX_THRESH:
                continue
            expanded = self._unclip(box)
            if expanded is None:
                continue
            box, short_side = self._mini_box(expanded.reshape(-1, 1, 2).astype(np.float32))
            if short_side < DET_MIN_SIZE + 2:
                continue
            box[:, 0] = np.clip(np.round(box[:, 0] / pred_w * src_w), 0, src_w)
            box[:, 1] = np.clip(np.round(box[:, 1] / pred_h * src_h), 0, src_h)
            bw = float(box[:, 0].max() - box[:, 0].min())
            bh = float(box[:, 1].max() - box[:, 1].min())
            if bh < BOX_MIN_HEIGHT or not BOX_MIN_RATIO <= bw / bh <= BOX_MAX_RATIO:
                continue
            boxes.append((box.astype(int).tolist(), round(score, 4)))
        boxes.sort(key=lambda item: item[1], reverse=True)
        return boxes[:MAX_BOXES]

    def _crop(self, image, box):
        cv2, np = self._cv2, self._np
        from PIL import Image
        points = np.array(box)
        h, w = image.shape[:2]
        x0, y0 = points.min(axis=0)
        x1, y1 = points.max(axis=0)
        pad_x = max(CROP_PAD_MIN, int(round((x1 - x0) * CROP_PAD_RATIO)))
        pad_y = max(CROP_PAD_MIN, int(round((y1 - y0) * CROP_PAD_RATIO)))
        crop = image[max(0, y0 - pad_y):min(h, y1 + pad_y), max(0, x0 - pad_x):min(w, x1 + pad_x)]
        ycrcb = cv2.cvtColor(crop, cv2.COLOR_BGR2YCrCb)
        ycrcb[:, :, 0] = self._clahe.apply(ycrcb[:, :, 0])
        rgb = cv2.cvtColor(cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR), cv2.COLOR_BGR2RGB)
        return Image.fromarray(rgb)

    # -- recognition ------------------------------------------------------
    def read_crops(self, crops) -> list[tuple[str, float]]:
        torch = self._torch
        if not crops:
            return []
        pixels = self._processor(images=crops, return_tensors="pt").pixel_values.to(self._device, self._dtype)
        with torch.inference_mode():
            output = self._model.generate(pixels, max_new_tokens=REC_MAX_NEW_TOKENS, num_beams=1, do_sample=False,
                                          output_scores=True, return_dict_in_generate=True)
            scores = self._model.compute_transition_scores(output.sequences, output.scores, normalize_logits=True)
        texts = self._processor.batch_decode(output.sequences, skip_special_tokens=True)
        eos = self._model.generation_config.eos_token_id
        eos = eos[0] if isinstance(eos, list) else eos
        generated = output.sequences[:, 1:]
        results = []
        for index, text in enumerate(texts):
            tokens = generated[index].tolist()
            length = tokens.index(eos) + 1 if eos in tokens else len(tokens)
            values = scores[index, :length].float()
            values = values[torch.isfinite(values)]
            confidence = float(torch.exp(values.mean())) if values.numel() else 0.0
            results.append((text.strip(), round(confidence, 4)))
        return results

    def run(self, image_path: Path) -> dict:
        started = time.perf_counter()
        load_ms = 0.0
        if not self._loaded:
            self.load()
            load_ms = (time.perf_counter() - started) * 1000
        cv2 = self._cv2
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            raise OcrError("Stored image cannot be decoded.")
        t0 = time.perf_counter()
        boxes = self.detect(image)
        t1 = time.perf_counter()
        crops = [self._crop(image, box) for box, _ in boxes]
        texts = self.read_crops(crops)
        t2 = time.perf_counter()
        reads = [{"box": box, "det_score": score, "text": text, "confidence": confidence}
                 for (box, score), (text, confidence) in zip(boxes, texts)]
        timings = {"det": round((t1 - t0) * 1000, 1), "rec": round((t2 - t1) * 1000, 1),
                   "total": round((t2 - t0) * 1000, 1)}
        if load_ms:
            timings["load"] = round(load_ms, 1)
        return {"reads": reads, "timings_ms": timings, "model_version": self.version}


# ---------------------------------------------------------------------------
# Runners: execute an engine off the event loop, one image at a time, with a timeout.
# ---------------------------------------------------------------------------
class InlineRunner:
    """Runs an engine in a private thread. Used by tests and when processes are unwanted.

    A timed-out call cannot be killed; its thread is abandoned and a fresh one is used.
    """

    def __init__(self, engine):
        self.engine = engine
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="room-ocr-inline")

    def preload(self, timeout: float) -> str:
        future = self._executor.submit(self.engine.load)
        self._wait(future, timeout)
        return getattr(self.engine, "version", "unknown")

    def recognize(self, image_path: Path, timeout: float) -> dict:
        return self._wait(self._executor.submit(self.engine.run, image_path), timeout)

    def _wait(self, future, timeout):
        try:
            return future.result(timeout=timeout)
        except FutureTimeout:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="room-ocr-inline")
            raise OcrTimeout(f"Recognition exceeded {timeout:.0f} s.") from None

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)


def _child_main(connection, model_dir: str, device: str):  # pragma: no cover - runs in child process
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    engine = RoomOcrEngine(model_dir, device)
    while True:
        try:
            message = connection.recv()
        except (EOFError, OSError):
            return
        if message is None:
            return
        kind, payload = message
        try:
            if kind == "load":
                engine.load()
                connection.send(("ok", engine.version))
            else:
                connection.send(("ok", engine.run(Path(payload))))
        except OcrUnavailable as error:
            connection.send(("unavailable", str(error)))
        except OcrError as error:
            connection.send(("error", str(error)))
        except Exception as error:
            connection.send(("error", f"{type(error).__name__}: {error}"[:500]))


class SubprocessRunner:
    """One long-lived child process holding the models; killed and respawned on timeout."""

    def __init__(self, model_dir: Path | str, device: str = "auto"):
        self.model_dir = str(model_dir)
        self.device = device
        self._context = multiprocessing.get_context("spawn")
        self._process = None
        self._connection = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self._process is not None and self._process.is_alive():
            return
        self._kill()
        parent, child = self._context.Pipe()
        process = self._context.Process(target=_child_main, args=(child, self.model_dir, self.device),
                                        name="room-ocr-engine", daemon=True)
        process.start()
        child.close()
        self._process, self._connection = process, parent

    def _kill(self):
        if self._connection is not None:
            self._connection.close()
        if self._process is not None:
            if self._process.is_alive():
                self._process.kill()
            self._process.join(5)
        self._process = self._connection = None

    def _call(self, kind: str, payload, timeout: float):
        with self._lock:
            self._ensure()
            try:
                self._connection.send((kind, payload))
                if not self._connection.poll(timeout):
                    self._kill()
                    raise OcrTimeout(f"Recognition exceeded {timeout:.0f} s; OCR process restarted.")
                status, data = self._connection.recv()
            except (EOFError, OSError, BrokenPipeError):
                self._kill()
                raise OcrError("OCR process exited unexpectedly; it will be restarted.") from None
        if status == "ok":
            return data
        if status == "unavailable":
            raise OcrUnavailable(data)
        raise OcrError(data)

    def preload(self, timeout: float) -> str:
        return self._call("load", None, timeout)

    def recognize(self, image_path: Path, timeout: float) -> dict:
        return self._call("run", str(image_path), timeout)

    def close(self):
        with self._lock:
            if self._connection is not None and self._process is not None and self._process.is_alive():
                try:
                    self._connection.send(None)
                    self._process.join(5)
                except (OSError, BrokenPipeError):
                    pass
            self._kill()


# ---------------------------------------------------------------------------
# Annotated preview (Pillow only, no OCR dependencies).
# ---------------------------------------------------------------------------
def render_annotated(image_path: Path, reads: list[dict] | None) -> bytes:
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont

    with Image.open(image_path) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=max(12, image.width // 45))
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    for read in reads or []:
        box = read.get("box") or []
        if len(box) != 4:
            continue
        points = [tuple(int(v) for v in point) for point in box]
        draw.polygon(points, outline=(250, 204, 21), width=3)
        ok = bool(read.get("room_id"))
        label = f"{read.get('text', '')!s}"[:24]
        if ok:
            label += f" -> {read['room_id']}{'*' if read.get('corrected') else ''}"
        if read.get("confidence") is not None:
            label += f" {float(read['confidence']):.2f}"
        x = min(point[0] for point in points)
        y = max(0, min(point[1] for point in points) - int(getattr(font, "size", 12)) - 6)
        left, top, right, bottom = draw.textbbox((x, y), label, font=font)
        draw.rectangle((left - 3, top - 2, right + 3, bottom + 2), fill=(22, 163, 74) if ok else (220, 38, 38))
        draw.text((x, y), label, fill=(255, 255, 255), font=font)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# CLI: one-time safetensors conversion and local diagnosis.
# ---------------------------------------------------------------------------
def _default_model_dir() -> str:
    return os.environ.get("PBL6_ROOM_OCR_MODEL_DIR", str(Path(__file__).resolve().parents[3] / "models" / "room_ocr"))


def convert_safetensors(model_dir: Path, output_dir: Path | None = None) -> Path:
    """Re-save TrOCR weights as model.safetensors (needed when torch < 2.6 refuses .bin)."""
    from transformers import VisionEncoderDecoderModel
    source = Path(model_dir) / REC_MODEL
    target = Path(output_dir) if output_dir else source
    model = VisionEncoderDecoderModel.from_pretrained(str(source), local_files_only=True, use_safetensors=False)
    model.save_pretrained(str(target), safe_serialization=True)
    return target / "model.safetensors"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.services.room_recognition")
    sub = parser.add_subparsers(dest="command", required=True)
    convert = sub.add_parser("convert-safetensors", help="Convert trocr-base-str/pytorch_model.bin to model.safetensors once.")
    convert.add_argument("--model-dir", default=_default_model_dir())
    convert.add_argument("--output-dir", default=None)
    recognize = sub.add_parser("recognize", help="Run the full pipeline on one JPEG and print JSON.")
    recognize.add_argument("image")
    recognize.add_argument("--model-dir", default=_default_model_dir())
    recognize.add_argument("--expected", default=None)
    recognize.add_argument("--pattern", default=os.environ.get("PBL6_ROOM_PATTERN", DEFAULT_PATTERN))
    recognize.add_argument("--allowed", default=os.environ.get("PBL6_ROOM_ALLOWED", ""))
    recognize.add_argument("--min-confidence", type=float, default=float(os.environ.get("PBL6_ROOM_MIN_CONFIDENCE", 0.7)))
    recognize.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    args = parser.parse_args(argv)
    try:
        if args.command == "convert-safetensors":
            print(convert_safetensors(Path(args.model_dir), Path(args.output_dir) if args.output_dir else None))
            return 0
        engine = RoomOcrEngine(args.model_dir, args.device)
        raw = engine.run(Path(args.image))
        allowed = [item.strip().upper() for item in args.allowed.split(",") if item.strip()]
        reads = analyze_reads(raw["reads"], pattern=args.pattern, allowed=allowed)
        conclusion = conclude(reads, args.expected, args.min_confidence, args.pattern)
        print(json.dumps({**raw, "reads": reads, **asdict(conclusion)}, ensure_ascii=False, indent=2))
        return 0
    except OcrError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
