"""PP-OCRv4 与检测+识别闭环测试：字符表/CTC/几何全离线，真机模型存在时跑端到端。"""
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

import ppocr_ocr as ocr
import plate_ocr_pipeline as pipe

PRACTICE = Path(__file__).resolve().parent.parent
DAY21 = PRACTICE.parent / "Day21" / "car" / "img"


def ocr_models_ready():
    try:
        ocr.resolve_ocr_models()
        return True
    except FileNotFoundError:
        return False


plate_ready = pytest.mark.skipif(
    not (ocr.MODELS_DIR / "license_plate_detection_lpd_yunet_2023mar.onnx").is_file()
    or not ocr_models_ready(),
    reason="缺少 LPD-YuNet 或 PP-OCRv4 模型",
)
ocr_ready = pytest.mark.skipif(not ocr_models_ready(), reason="缺少 PP-OCRv4 模型")


# ---------- 离线：字符表与 CTC ----------

def test_charset_alignment_6625_and_blank_zero():
    chars = ocr.load_charset(ocr.MODELS_DIR / "ch_PP-OCR_keys_v1.txt")
    assert len(chars) == 6625        # [""] + 6623 字典字符 + [""]
    assert chars[0] == "" and chars[-1] == ""
    assert chars[1] == "'"           # 字典首字符落在索引 1


def test_ctc_greedy_merges_repeats_and_drops_blank():
    chars = ["", "黑", "E", "·", "9", "", "X"]
    idx = [0, 1, 1, 0, 2, 0, 3, 4, 4, 4, 0, 0, 4, 0, 6]
    probs = [0.9] * len(idx)
    text, score = ocr.ctc_greedy_decode(idx, probs, chars)
    # 连续 4,4,4 合并为一个 9；blank 隔开的 0,0,4 再输出一个 9
    assert text == "黑E·99X"
    assert score == pytest.approx(0.9)


def test_ctc_greedy_empty_result():
    assert ocr.ctc_greedy_decode([0, 0, 0], [0.9, 0.9, 0.9], ["", "A"]) == ("", 0.0)


# ---------- 离线：四点排序与透视 ----------

def test_sort_quad_handles_shuffled_order():
    tl, tr, br, bl = (10.0, 10.0), (110.0, 14.0), (108.0, 44.0), (8.0, 40.0)
    assert ocr.sort_quad([bl, br, tl, tr]) == (tl, tr, br, bl)
    assert ocr.sort_quad([tr, tl, bl, br]) == (tl, tr, br, bl)


def test_sort_quad_rejects_non_quad():
    with pytest.raises(ValueError, match="需要 4 个顶点"):
        ocr.sort_quad([(0, 0), (1, 1)])


def test_warp_quad_rectifies_synthetic_plate():
    bgr = np.zeros((120, 240, 3), dtype=np.uint8)
    cv2.rectangle(bgr, (20, 40), (220, 80), (200, 100, 50), -1)
    quad = ((20.0, 40.0), (220.0, 40.0), (220.0, 80.0), (20.0, 80.0))
    crop = ocr.warp_quad(bgr, quad, min_height=48)
    assert crop.shape == (48, 200, 3)
    assert crop[24, 100].tolist() == [200, 100, 50]


# ---------- 离线：CLI 诊断 ----------

def test_resolve_ocr_models_missing_gives_hint(tmp_path):
    with pytest.raises(FileNotFoundError, match="--download|curl -fL"):
        ocr.resolve_ocr_models(tmp_path, download=False)


@ocr_ready  # CLI 先解析模型再读图，无模型时走 --download 提示而非图片报错
def test_cli_missing_image():
    proc = subprocess.run(
        [sys.executable, str(PRACTICE / "ppocr_ocr.py"), "--image", "no_such_image.jpg"],
        capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 1
    assert "图片无法读取" in proc.stderr


# ---------- 真机：PP-OCRv4 与闭环 ----------

@ocr_ready
def test_ppocr_pipeline_reads_plate_text():
    pipeline = ocr.PpocrPipeline(*ocr.resolve_ocr_models())
    results = pipeline.recognize(cv2.imread(str(DAY21 / "3.jpg")))
    texts = [r.text for r in results]
    assert any("9999" in t for t in texts), texts
    assert all(0.0 <= r.score <= 1.0 for r in results)


@plate_ready
def test_plate_ocr_pipeline_reads_blue_and_black_plates():
    pipeline = pipe.PlateOcrPipeline()
    blue = pipeline.run(cv2.imread(str(DAY21 / "0.jpg")), min_text_score=0.5)
    assert len(blue) == 1
    assert "苏C" in blue[0].text and "866" in blue[0].text and blue[0].text_score > 0.8
    black = pipeline.run(cv2.imread(str(DAY21 / "5.jpg")), min_text_score=0.5)
    assert len(black) == 1
    assert "鲁A" in black[0].text and black[0].text_score > 0.9


@plate_ready
def test_cli_both_json_and_output(tmp_path):
    out = tmp_path / "annotated.jpg"
    proc = subprocess.run(
        [sys.executable, str(PRACTICE / "plate_ocr_pipeline.py"),
         "--mode", "both", "--min-text-score", "0.5",
         "--image", str(DAY21 / "3.jpg"), "--output", str(out), "--json"],
        capture_output=True, text=True, timeout=40,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "both"
    assert payload["plates"][0]["text"] and payload["plates"][0]["text_score"] > 0.8
    assert out.is_file() and cv2.imread(str(out)) is not None
