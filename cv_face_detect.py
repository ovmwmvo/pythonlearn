"""Day09 现代版对照：面向接口的人脸/视频检测（第 7 周）。

原 `Day09` 五份代码（OpenCV.py / face.py / video.py / VideoCapture.py / watchdog.py）
围绕 Haar 级联 + PIL 混用 + `os.getcwd() + "\\\\"` 拼路径，主要问题：

| # | Day09 原写法 | 现代版修法 |
|---|---|---|
| 1 | `os.getcwd()+"\\\\images\\\\heying.jpg"` 依赖工作目录、反斜杠写死 | `Path(__file__)` / 参数传入，跨平台且可从任意 cwd 运行 |
| 2 | `cv2.imread` / `CascadeClassifier` 返回 `None` 不检查 | 显式校验文件存在、图像非空、检测器非空 |
| 3 | OpenCV 5.1 已移除 `cv2.CascadeClassifier` | 定义 `FaceDetector` 接口，首选 YuNet ONNX DNN；Haar 保留为兼容层 |
| 4 | cv2(BGR) 与 PIL(RGB) 混用，注释还把 PIL 的 outline 说成 BGR | 统一 OpenCV 绘制，BGR 语义一致，少一次编解码 |
| 5 | `frame[y-10:y+h+10, x-10:x+w+10]` 负索引越界/回绕 | `pad_crop()` 用 `max/min` 夹紧到图像边界 |
| 6 | `cv2.imwrite(..., [IMWRITE_PNG_COMPRESSION, 9])` 存 .jpg | JPEG 用 `IMWRITE_JPEG_QUALITY` |
| 7 | `cap.release()` / `destroyAllWindows()` 无 `finally` | `try/finally` 保证资源释放 |
| 8 | `importlib.reload(sys)`（Python 2 遗留） | 删除 |
| 9 | `imshow/waitKey` 硬编码，无 GUI 环境直接崩 | 纯计算核心 + 可选显示，默认无头可跑 |

对照 Java：≈ 定义 `interface FaceDetector`，`YuNetDetector` / `CascadeDetector` 是两个实现，
业务层只依赖接口，测试时可注入假实现，不依赖模型文件或摄像头。

YuNet ONNX 模型（可选，用于真机人脸检测）：
    https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
"""
import argparse
import logging
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

LOGGER = logging.getLogger("cv_face_detect")
YUNET_MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
    "face_detection_yunet_2023mar.onnx"
)


@dataclass(frozen=True)
class Box:
    """人脸框 (x, y, w, h)，统一使用图像像素坐标。"""

    x: int
    y: int
    w: int
    h: int

    @property
    def area(self):
        return self.w * self.h

    def to_xyxy(self):
        return (self.x, self.y, self.x + self.w, self.y + self.h)


class FaceDetector(ABC):
    """检测器接口：业务层只认 detect()，不关心底层是 DNN 还是 Haar。"""

    @abstractmethod
    def detect(self, image_bgr: np.ndarray) -> list[Box]:
        raise NotImplementedError


class YuNetDetector(FaceDetector):
    """OpenCV Zoo YuNet ONNX 人脸检测器（现代方案，替代 Haar 级联）。"""

    def __init__(self, model_path, score_threshold=0.6, nms_threshold=0.3,
                 input_size=(320, 320)):
        path = Path(model_path)
        if not path.is_file():
            raise RuntimeError(
                f"YuNet 模型不存在: {path}；请下载 ONNX 模型到该路径：\n  {YUNET_MODEL_URL}"
            )
        self.detector = cv2.FaceDetectorYN_create(
            str(path), "", input_size, score_threshold, nms_threshold
        )
        if self.detector is None:
            raise RuntimeError(f"YuNet 模型加载失败: {path}")

    def detect(self, image_bgr):
        h, w = image_bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(image_bgr)
        if faces is None:
            return []
        # YuNet 每条结果：[x, y, w, h, confidence, 5 个关键点(x,y) ...]
        return [Box(*map(int, row[:4])) for row in faces]


class CascadeDetector(FaceDetector):
    """Haar 级联兼容层：仅适用于仍带 CascadeClassifier 的 OpenCV 4.x。"""

    def __init__(self, cascade_path):
        if not hasattr(cv2, "CascadeClassifier"):
            raise RuntimeError(
                f"当前 OpenCV {cv2.__version__} 已移除 cv2.CascadeClassifier；"
                "请改用 --backend yunet 并提供 YuNet ONNX 模型"
            )
        path = Path(cascade_path)
        if not path.is_file():
            raise RuntimeError(f"Haar 级联文件不存在: {path}")
        self.cascade = cv2.CascadeClassifier(str(path))
        if self.cascade.empty():
            raise RuntimeError(f"Haar 级联加载失败: {path}")

    def detect(self, image_bgr):
        gray = (cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
                if image_bgr.ndim == 3 else image_bgr)
        rects = self.cascade.detectMultiScale(
            gray, scaleFactor=1.2, minNeighbors=3, minSize=(32, 32)
        )
        return [Box(*map(int, r)) for r in rects]


def read_image(path):
    """读图并校验；修复原版 imread 返回 None 仍继续访问 img.ndim 的问题。"""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"图片不存在: {p}")
    img = cv2.imread(str(p))
    if img is None:
        raise ValueError(f"无法解码图片: {p}")
    return img


def pad_crop(frame, box: Box, pad=10):
    """带边界保护的人脸裁剪，替代原版越界的 frame[y-10:y+h+10, ...]。"""
    h, w = frame.shape[:2]
    x1, y1 = max(0, box.x - pad), max(0, box.y - pad)
    x2, y2 = min(w, box.x + box.w + pad), min(h, box.y + box.h + pad)
    return frame[y1:y2, x1:x2]


def draw_boxes(frame, boxes, color=(0, 255, 0), label=None):
    """统一用 OpenCV 画框（BGR）；label 为 True 时在框上标序号。"""
    out = frame.copy()
    for idx, box in enumerate(boxes, 1):
        x1, y1, x2, y2 = box.to_xyxy()
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)
        if label:
            cv2.putText(out, str(idx), (x1, max(16, y1 - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
    return out


def _save_crops(frame, boxes, crop_dir, pad, prefix="face"):
    crop_dir = Path(crop_dir)
    crop_dir.mkdir(parents=True, exist_ok=True)  # 原版 os.mkdir 重复运行会报错
    saved = 0
    for idx, box in enumerate(boxes):
        crop = pad_crop(frame, box, pad=pad)
        if crop.size:
            # .jpg 用 JPEG 质量而不是已废弃的 PNG_COMPRESSION 参数
            cv2.imwrite(str(crop_dir / f"{prefix}_{idx:04d}.jpg"),
                        crop, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
            saved += 1
    return saved


def detect_image(image_path, detector: FaceDetector, output=None,
                 crop_dir=None, pad=10):
    """单图检测 + 可选保存绘制结果与裁剪人脸；返回统计 dict。"""
    frame = read_image(image_path)
    boxes = detector.detect(frame)
    result = {"path": str(image_path), "faces": len(boxes), "boxes": boxes}
    if output:
        cv2.imwrite(str(output), draw_boxes(frame, boxes, label=True))
    if crop_dir is not None:
        result["crops"] = _save_crops(frame, boxes, crop_dir, pad)
    return result


def scan_video(source, detector: FaceDetector, max_frames=None,
               crop_dir=None, pad=10):
    """逐帧统计人脸；无 GUI、可处理视频文件或摄像头编号，finally 保证释放。"""
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频源: {source}")
    frames = face_frames = total_faces = crops = 0
    try:
        while True:
            if max_frames is not None and frames >= max_frames:
                break
            ok, frame = cap.read()
            if not ok:
                break
            frames += 1
            boxes = detector.detect(frame)
            if boxes:
                face_frames += 1
                total_faces += len(boxes)
                if crop_dir is not None:
                    crops += _save_crops(frame, boxes, crop_dir, pad,
                                         prefix=f"f{frames:04d}")
    finally:
        cap.release()
    return {
        "source": str(source),
        "frames": frames,
        "face_frames": face_frames,
        "total_faces": total_faces,
        "crops": crops,
    }


def build_detector(backend, yunet_model=None, cascade_path=None):
    if backend == "yunet":
        if not yunet_model:
            raise ValueError("使用 --backend yunet 必须通过 --model 指定 ONNX 模型路径")
        return YuNetDetector(yunet_model)
    if backend == "cascade":
        return CascadeDetector(cascade_path or "haarcascade_frontalface_default.xml")
    raise ValueError(f"未知后端: {backend!r}（可选 yunet / cascade）")


def build_parser():
    parser = argparse.ArgumentParser(prog="cv_face_detect", description="Day09 现代版人脸/视频检测")
    parser.add_argument("--backend", default="yunet", choices=["yunet", "cascade"])
    parser.add_argument("--model", default=None, help="YuNet ONNX 模型路径")
    parser.add_argument("--cascade", default=None, help="Haar 级联 XML 路径（OpenCV 4.x）")
    parser.add_argument("--image", default=None, help="输入图片路径")
    parser.add_argument("--video", default=None, help="输入视频路径或摄像头编号")
    parser.add_argument("--output", default=None, help="绘制结果图保存路径")
    parser.add_argument("--crop-dir", default=None, help="人脸裁剪输出目录")
    parser.add_argument("--max-frames", type=int, default=None, help="最多处理几帧")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(levelname)s %(name)s: %(message)s", force=True)
    try:
        detector = build_detector(args.backend, args.model, args.cascade)
        if args.image:
            result = detect_image(args.image, detector, args.output, args.crop_dir)
            print(f"检测完成：{result['faces']} 张人脸 -> {result['path']}")
        elif args.video is not None:
            source = int(args.video) if args.video.isdigit() else args.video
            result = scan_video(source, detector, args.max_frames, args.crop_dir)
            print(f"视频统计：{result}")
        else:
            raise ValueError("请指定 --image 或 --video")
        return 0
    except (RuntimeError, ValueError, cv2.error) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
