"""Day09 / Day21 OpenCV 现代版对照的离线测试。

除真实车牌素材 `Day21/car/img/3.jpg` 外全部使用合成图像与临时视频，
无摄像头、无 GUI、无 ONNX 模型依赖，CI 可直接运行。
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

import cv_face_detect as cfd
import cv_plate_locator as cpl

ROOT = Path(__file__).resolve().parents[2]
PLATE_SAMPLE = ROOT / "Day21" / "car" / "img" / "3.jpg"


class FakeFaceDetector(cfd.FaceDetector):
    """注入用假检测器：不依赖模型文件即可覆盖完整业务流程。"""

    def __init__(self, boxes):
        self.boxes = list(boxes)
        self.calls = 0

    def detect(self, image_bgr):
        self.calls += 1
        return self.boxes


def make_blue_plate_image():
    """合成一张带蓝色矩形的图（BGR 蓝 = (200, 100, 20)，HSV H≈110）。"""
    img = np.zeros((240, 320, 3), dtype=np.uint8)
    img[80:120, 60:260] = (200, 100, 20)
    return img


# ---------- Day21 车牌定位 ----------

def test_uint8_underflow_fixed():
    """原版 (uint8(H)-115)**2 减法下溢 + 平方溢出，会把 H=90 误判为蓝色。"""
    hs = (90, 105, 130)  # 90 距 115 为 25，本应排除；105 应命中；130 应排除
    hsv = np.array([[[h, 200, 150] for h in hs]], dtype=np.uint8)
    bgr = np.array([[[150, 100, 20]] * 3], dtype=np.uint8)
    with np.errstate(over="ignore"):
        old = [[bool((np.uint8(h) - 115) ** 2 < 15 ** 2) for h in hs]]
    new = (np.abs(hsv[:, :, 0].astype(np.int16) - 115) < 15)
    with np.errstate(over="ignore"):
        assert int(np.uint8(90) - 115) == 231  # uint8 减法下溢（非 -25）
    assert old == [[True, True, False]]     # H=90 误判为蓝色
    assert new.tolist() == [[False, True, False]]
    assert cpl.blue_plate_mask(bgr, hsv).ravel().tolist() == [0, 255, 0]


def test_blue_plate_mask_vectorized_matches_reference():
    rng = np.random.default_rng(7)
    hsv = rng.integers(0, 180, size=(32, 48), dtype=np.uint8)
    b = rng.integers(0, 256, size=(32, 48), dtype=np.uint8)
    r = rng.integers(0, 256, size=(32, 48), dtype=np.uint8)
    bgr = np.stack([b, np.zeros_like(b), r], axis=2)
    hsv3 = np.stack([hsv, np.zeros_like(hsv), np.zeros_like(hsv)], axis=2)
    got = cpl.blue_plate_mask(bgr, hsv3)
    expected = np.where((np.abs(hsv.astype(np.int16) - 115) < 15) & (b > 70) & (r < 40),
                        255, 0).astype(np.uint8)
    assert np.array_equal(got, expected)


@pytest.mark.skipif(not PLATE_SAMPLE.is_file(),
                    reason="真实车牌素材来自仓库外的 Day21 教学目录，CI 不存在")
def test_locate_plate_on_real_sample():
    assert PLATE_SAMPLE.is_file()
    result = cpl.locate_plate(str(PLATE_SAMPLE))
    assert result["contour"] is not None
    assert result["rectified"].shape == (140, 440, 3)
    assert result["quad"].shape == (4, 2)
    annotated = cpl.annotate(result["bgr"], result["quad"])
    assert np.any(annotated[:, :, 2] == 255)  # 画了红色 BGR=(0,0,255) 框


def test_locate_plate_blank_image_does_not_crash(tmp_path):
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    binary = cpl.enhance_mask(cpl.blue_plate_mask(blank))
    assert cpl.find_plate_contour(binary) is None
    tmp = tmp_path / "blank.jpg"
    cv2.imwrite(str(tmp), blank)
    result = cpl.locate_plate(str(tmp))
    assert result["contour"] is None
    assert result["rectified"] is None


def test_order_quad_is_order_independent():
    quad = np.float32([[10, 20], [110, 20], [110, 60], [10, 60]])  # TL,TR,BR,BL
    expected = cpl.order_quad(quad)
    for perm in ([2, 0, 3, 1], [3, 1, 0, 2], [1, 3, 2, 0]):
        assert np.allclose(cpl.order_quad(quad[perm]), expected)


def test_plate_cli_and_missing_image(tmp_path, capsys):
    import cv2
    sample = tmp_path / "synthetic_plate.jpg"
    assert cv2.imwrite(str(sample), make_blue_plate_image())
    assert cpl.main(["--image", str(sample), "--output-dir", str(tmp_path)]) == 0
    assert "命中" in capsys.readouterr().out
    assert (tmp_path / "annotated.jpg").is_file()
    assert (tmp_path / "binary.jpg").is_file()
    assert (tmp_path / "rectified.jpg").is_file()
    assert cpl.main(["--image", str(tmp_path / "not_exist.jpg")]) == 1


# ---------- Day09 人脸 / 视频 ----------

def test_face_detector_interface():
    with pytest.raises(TypeError):
        cfd.FaceDetector()


def test_pad_crop_bounds_and_draw_boxes():
    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    crop = cfd.pad_crop(frame, cfd.Box(0, 0, 30, 30), pad=10)
    assert crop.shape[:2] == (40, 40)  # 左上夹紧，不产生负索引回绕
    crop2 = cfd.pad_crop(frame, cfd.Box(180, 80, 30, 30), pad=10)
    assert crop2.shape[:2] == (30, 30)  # 右下夹紧
    drawn = cfd.draw_boxes(frame, [cfd.Box(10, 10, 20, 20)], color=(0, 255, 0))
    assert drawn[10, 10].tolist() == [0, 255, 0]
    assert frame[10, 10].tolist() == [0, 0, 0]  # 不改原图


def test_detect_image_end_to_end(tmp_path):
    img = make_blue_plate_image()
    src = tmp_path / "in.jpg"
    cv2.imwrite(str(src), img)
    boxes = [cfd.Box(60, 80, 80, 40), cfd.Box(180, 80, 60, 40)]
    det = FakeFaceDetector(boxes)
    out = tmp_path / "drawn.jpg"
    crops = tmp_path / "crops"
    res = cfd.detect_image(str(src), det, output=str(out), crop_dir=str(crops))
    assert res["faces"] == 2 and res["crops"] == 2
    assert det.calls == 1
    assert out.is_file() and len(list(crops.glob("face_*.jpg"))) == 2
    assert cfd.read_image(str(out)).shape == img.shape


def test_scan_video_end_to_end(tmp_path):
    video = tmp_path / "sample.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"XVID"), 10, (64, 48))
    assert writer.isOpened()
    for _ in range(5):
        writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
    writer.release()
    det = FakeFaceDetector([cfd.Box(10, 10, 20, 20), cfd.Box(30, 10, 20, 20)])
    crops = tmp_path / "vcrops"
    stats = cfd.scan_video(str(video), det, crop_dir=str(crops))
    assert stats == {"source": str(video), "frames": 5, "face_frames": 5,
                     "total_faces": 10, "crops": 10}
    assert det.calls == 5
    assert len(list(crops.glob("f*.jpg"))) == 10


def test_detector_missing_model_and_compat_diagnosis():
    with pytest.raises(RuntimeError, match="face_detection_yunet"):
        cfd.YuNetDetector("D:/definitely/not/a/model.onnx")
    with pytest.raises(ValueError, match="--model"):
        cfd.build_detector("yunet")
    with pytest.raises(ValueError, match="未知后端"):
        cfd.build_detector("unknown")
    if hasattr(cv2, "CascadeClassifier"):
        xml = ROOT / "Day09" / "haarcascade" / "haarcascade_frontalface_alt.xml"
        if xml.is_file():
            assert not cfd.CascadeDetector(xml).cascade.empty()
        else:
            with pytest.raises(RuntimeError, match="级联文件不存在"):
                cfd.CascadeDetector(xml)
    else:
        with pytest.raises(RuntimeError, match="已移除"):
            cfd.CascadeDetector("anything.xml")


def test_face_cli_missing_inputs():
    assert cfd.main(["--backend", "yunet"]) == 1
