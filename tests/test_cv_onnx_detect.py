"""cv_onnx_detect 测试：解码/几何/CLI 全离线覆盖；真机模型存在时额外跑集成验证。"""
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

import cv_onnx_detect as d

PRACTICE = Path(__file__).resolve().parent.parent
DAY09 = PRACTICE.parent / "Day09" / "images"
DAY21 = PRACTICE.parent / "Day21" / "car" / "img"


def model_ready(task):
    spec = d.MODEL_SPECS[task]
    path = Path(d.MODELS_DIR) / spec.filename
    return path.is_file() and path.stat().st_size > 1024


requires_face = pytest.mark.skipif(not model_ready("face"), reason="缺少 YuNet ONNX 模型")
requires_plate = pytest.mark.skipif(not model_ready("plate"), reason="缺少 LPD-YuNet ONNX 模型")
requires_yolo = pytest.mark.skipif(not model_ready("yolo"), reason="缺少 YOLOX ONNX 模型")


# ---------- 通用几何与模型定位 ----------

def test_clamp_box_normalizes_and_clips():
    assert d.clamp_box(100, 20, 10, 80, 640, 480) == (10, 20, 100, 80)
    assert d.clamp_box(-30, -10, 999, 999, 320, 240) == (0, 0, 320, 240)


def test_letterbox_preserves_aspect_and_ratio():
    bgr = np.full((100, 200, 3), 7, dtype=np.uint8)
    canvas, ratio = d.letterbox_rgb(bgr, target=640)
    assert ratio == 3.2
    assert canvas.shape == (640, 640, 3)
    # 等比缩放到 320×640：宽度铺满，底部 320 行留灰边
    assert canvas[319, 639].tolist() == [7.0, 7.0, 7.0]
    assert canvas[320, 0].tolist() == [114.0, 114.0, 114.0]
    assert canvas[639, 639].tolist() == [114.0, 114.0, 114.0]


def test_resolve_model_missing_gives_download_hint(tmp_path):
    with pytest.raises(FileNotFoundError, match="--download"):
        d.resolve_model("face", models_dir=tmp_path)
    with pytest.raises(ValueError, match="未知任务"):
        d.resolve_model("unknown")


def test_detector_is_abstract():
    with pytest.raises(TypeError):
        d.OnnxDetector()


def test_draw_detections_does_not_mutate_and_respects_filter():
    src = np.zeros((100, 100, 3), dtype=np.uint8)
    dets = [d.Detection("car", 0.9, (10, 10, 50, 50)),
            d.Detection("person", 0.8, (60, 60, 90, 90))]
    out = d.draw_detections(src, dets, label_filter=["car"])
    assert np.array_equal(src, np.zeros_like(src))
    # car 区域被画了框，person 区域应 untouched
    assert out[10, 30].any()
    assert not out[60, 75].any()


# ---------- LPD-YuNet 解码（不依赖模型文件） ----------

def test_lpd_priors_count_and_normalization():
    priors = d.LpdYuNetPlateDetector.generate_priors(320, 240)
    assert priors.shape[1] == 4
    assert 2000 < len(priors) < 10000
    assert np.all((priors[:, 0] > 0) & (priors[:, 0] < 1))
    assert np.all((priors[:, 1] > 0) & (priors[:, 1] < 1))
    assert np.all(priors[:, 2:] > 0)


def test_lpd_decode_corner_and_score_formula():
    det = object.__new__(d.LpdYuNetPlateDetector)
    det.priors = np.array([[0.5, 0.5, 0.1, 0.1]], dtype=np.float32)
    loc = np.zeros((1, 14), dtype=np.float32)
    loc[0, [4, 6, 10, 12]] = 1.0   # 四个角点 x 偏移 +1 * 0.1 * 0.1 * 320 = 3.2
    conf = np.array([[0.0, 0.64]], dtype=np.float32)
    iou = np.array([[0.81]], dtype=np.float32)
    out = det.decode((loc, conf, iou), 320, 240)
    assert out.shape == (1, 9)
    assert out[0, 0] == pytest.approx(160 + 3.2, abs=0.01)
    assert out[0, 1] == pytest.approx(120, abs=0.01)
    assert out[0, -1] == pytest.approx(0.72, abs=1e-4)   # sqrt(0.64*0.81)


# ---------- YOLOX 网格与解码（不依赖模型文件） ----------

def test_yolox_grids_sum_to_8400():
    grids, strides = d.YoloXDetector._build_grids(640)
    assert grids.shape == (1, 8400, 2)
    assert strides.shape == (1, 8400, 1)
    assert set(strides.ravel().tolist()) == {8.0, 16.0, 32.0}


def test_yolox_decode_finds_injected_car_and_filters_low_obj():
    yolo = object.__new__(d.YoloXDetector)
    yolo.grids, yolo.expanded_strides = d.YoloXDetector._build_grids(640)
    yolo.confidence, yolo.nms, yolo.obj_threshold = 0.5, 0.5, 0.5
    yolo.classes = d.COCO_CLASSES

    pred = np.zeros((1, 8400, 85), dtype=np.float32)
    # 在 stride=8 层 (grid 20,20) 注入一辆 car（COCO id=2），中心 (160,160)
    idx = 20 * 80 + 20
    pred[0, idx, 0:2] = [20, 20]
    pred[0, idx, 2:4] = [np.log(5.0), np.log(10.0)]  # 640 尺度下 40x80，原图 ratio=2 下 20x40
    pred[0, idx, 4] = 0.90
    pred[0, idx, 5 + 2] = 0.95                        # obj*cls = 0.855
    # 注入一个低 obj 的高分类分目标，应被 obj_threshold 过滤
    pred[0, idx + 1, 4] = 0.10
    pred[0, idx + 1, 5 + 0] = 0.99

    dets = yolo.decode(pred, ratio=2.0, width=320, height=320)
    assert len(dets) == 1
    assert dets[0].label == "car" and dets[0].cls_id == 2
    assert dets[0].score == pytest.approx(0.855, abs=1e-3)
    assert dets[0].bbox == (150, 140, 170, 180)


# ---------- CLI ----------

def test_cli_list_models():
    proc = subprocess.run(
        [sys.executable, str(PRACTICE / "cv_onnx_detect.py"), "--list-models"],
        capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0
    for task in ("face", "plate", "yolo"):
        assert task in proc.stdout


def test_cli_missing_model_diagnostic(tmp_path):
    import cv2
    import numpy as np
    img = tmp_path / "dummy.jpg"
    assert cv2.imencode(".jpg", np.zeros((32, 48, 3), np.uint8))[1].tofile(str(img)) is None
    proc = subprocess.run(
        [sys.executable, str(PRACTICE / "cv_onnx_detect.py"),
         "--task", "face", "--image", str(img),
         "--models-dir", str(tmp_path)],
        capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 1
    assert "--download" in proc.stderr


# ---------- 真机 ONNX 集成（模型存在才执行，CI 无模型自动跳过） ----------

@requires_face
def test_yunet_detects_five_faces_with_landmarks():
    det = d.YuNetFaceDetector(d.resolve_model("face"))
    img = cv2.imread(str(DAY09 / "heying.jpg"))
    dets = det.detect(img)
    assert len(dets) >= 4
    for item in dets:
        assert item.label == "face" and item.score > 0.8
        assert len(item.points) == 5
        x1, y1, x2, y2 = item.bbox
        assert 0 <= x1 < x2 <= img.shape[1] and 0 <= y1 < y2 <= img.shape[0]


@requires_plate
def test_lpd_yunet_detects_chinese_plate():
    det = d.LpdYuNetPlateDetector(d.resolve_model("plate"))
    img = cv2.imread(str(DAY21 / "3.jpg"))
    dets = det.detect(img)
    assert len(dets) >= 1
    assert dets[0].label == "plate" and dets[0].score > 0.9
    assert len(dets[0].points) == 4
    x1, y1, x2, y2 = dets[0].bbox
    assert 150 < x1 < 250 and 150 < y1 < 220 and (x2 - x1) > 80


@requires_yolo
def test_yolox_detects_cars():
    det = d.YoloXDetector(d.resolve_model("yolo"), confidence=0.7)
    img = cv2.imread(str(DAY21 / "0.jpg"))
    cars = [x for x in det.detect(img) if x.label == "car"]
    assert len(cars) >= 2
    assert max(x.score for x in cars) > 0.85


@requires_plate
def test_cli_json_output_end_to_end():
    proc = subprocess.run(
        [sys.executable, str(PRACTICE / "cv_onnx_detect.py"),
         "--task", "plate", "--image", str(DAY21 / "3.jpg"), "--json"],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["count"] >= 1
    assert payload["detections"][0]["label"] == "plate"
