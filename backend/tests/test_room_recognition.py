"""Room-name filter, single-image conclusion and (optionally) the real OCR models."""
import importlib.util
import io
from pathlib import Path

import pytest

from app.services.room_recognition import (Conclusion, RoomOcrEngine, SubprocessRunner, analyze_reads,
                                           conclude, normalize_room)

ALLOWED = ("E2.101", "E2.102", "E2.103", "E2.104", "E2.105")
MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "room_ocr"


@pytest.mark.parametrize("raw", ["E2.104", "E2104", "E2-104", "e2 104", "E2:104", "E2_104", "E2·104", " E2.104. "])
def test_exact_reads_including_reinserted_dot_are_not_corrected(raw):
    read = normalize_room(raw)
    assert (read.room_id, read.corrected) == ("E2.104", False)


@pytest.mark.parametrize("raw", ["E2.1O4", "32.104", "EZ.104", "E2.1D4", "E2.IO4"])
def test_position_aware_confusions_are_corrected(raw):
    read = normalize_room(raw)
    assert (read.room_id, read.corrected) == ("E2.104", True)


def test_allow_list_snaps_single_substitution_and_marks_corrected():
    assert normalize_room("F2.104", allowed=ALLOWED).room_id == "E2.104"
    assert normalize_room("F2.104", allowed=ALLOWED).corrected is True
    assert normalize_room("F2.104").room_id is None          # without allow-list: pattern rejects
    assert normalize_room("E2.104", allowed=ALLOWED).corrected is False
    assert normalize_room("E2.109", allowed=ALLOWED).room_id is None   # ambiguous neighbours
    assert normalize_room("E2.199", allowed=ALLOWED).room_id is None   # too far


@pytest.mark.parametrize("raw", ["109", "EXIT", "E2.04", "E2.10", "", "E2.1045", "PE2.104", "E2.1X4"])
def test_non_room_text_is_rejected(raw):
    assert normalize_room(raw).room_id is None
    assert normalize_room(raw, allowed=ALLOWED).room_id is None


def test_custom_pattern():
    assert normalize_room("B1.201", pattern=r"^B1\.[0-9]{3}$").room_id == "B1.201"
    assert normalize_room("E2.104", pattern=r"^B1\.[0-9]{3}$").room_id is None


def reads(*items):
    return analyze_reads([{"text": text, "confidence": confidence, "box": [], "det_score": 0.9}
                          for text, confidence in items])


@pytest.mark.parametrize("items, expected, result", [
    ([("E2.104", 0.95)], "E2.104", Conclusion("recognized", "E2.104", 0.95, "match")),
    ([("E2104", 0.95)], None, Conclusion("recognized", "E2.104", 0.95, "no_expected")),
    ([("E2.104", 0.95)], "E2.105", Conclusion("recognized", "E2.104", 0.95, "mismatch")),
    ([("E2.1O4", 0.95)], "E2.104", Conclusion("uncertain", "E2.104", 0.95, "match")),
    ([("E2.104", 0.5)], "E2.104", Conclusion("uncertain", "E2.104", 0.5, "match")),
    ([("E2.104", 0.9), ("E2.105", 0.8)], "E2.104", Conclusion("uncertain", "E2.104", 0.9, "match")),
    ([("E2.104", 0.8), ("E2.104", 0.9), ("EXIT", 0.99)], "E2.104", Conclusion("recognized", "E2.104", 0.9, "match")),
    ([("EXIT", 0.99), ("109", 0.99)], "E2.104", Conclusion("not_found", None, None, None)),
    ([], None, Conclusion("not_found", None, None, "no_expected")),
])
def test_single_image_conclusion_is_conservative(items, expected, result):
    assert conclude(reads(*items), expected, 0.7) == result


def test_uncorrected_read_is_preferred_over_a_more_confident_correction():
    assert conclude(reads(("E2.1O4", 0.99), ("E2.104", 0.8)), "E2.104", 0.7).result == "recognized"


def ocr_stack_available():
    return all(importlib.util.find_spec(name) for name in ("cv2", "numpy", "onnxruntime", "torch", "transformers"))


def synthetic_sign(path: Path, text="E2.104"):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (640, 480), (196, 190, 178))
    draw = ImageDraw.Draw(image)
    draw.rectangle((200, 170, 440, 270), fill=(20, 70, 160))
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 56)
    except OSError:
        font = ImageFont.load_default(size=56)
    draw.text((320, 220), text, fill="white", font=font, anchor="mm")
    image.save(path, quality=90)
    return path


@pytest.mark.skipif(not (MODEL_DIR / "ch_PP-OCRv4_det_infer.onnx").is_file() or not ocr_stack_available(),
                    reason="models/room_ocr or OCR dependencies not installed")
def test_real_models_read_a_synthetic_blue_room_sign(tmp_path):
    image = synthetic_sign(tmp_path / "sign.jpg")
    runner = SubprocessRunner(MODEL_DIR, "cpu")
    try:
        raw = runner.recognize(image, timeout=300)
    finally:
        runner.close()
    analyzed = analyze_reads(raw["reads"])
    conclusion = conclude(analyzed, "E2.104", 0.7)
    assert conclusion.room_id == "E2.104", raw
    assert conclusion.match == "match"
    assert raw["timings_ms"]["det"] > 0 and raw["timings_ms"]["rec"] > 0
    assert raw["model_version"].startswith("ppocrv4-det-onnx+trocr-base-str/cpu-fp32")


def test_missing_model_files_are_reported_without_absolute_paths(tmp_path):
    engine = RoomOcrEngine(tmp_path / "nowhere")
    with pytest.raises(Exception) as failure:
        engine.check_files()
    assert "ch_PP-OCRv4_det_infer.onnx" in str(failure.value)
    assert str(tmp_path) not in str(failure.value)
