"""现代 ONNX 目标检测统一封装（第 10 周）：人脸 / 车牌 / COCO 通用检测。

Day09 用 Haar 级联、Day21 用 HSV 阈值 + 轮廓，都需要针对场景手搓特征；
现代做法是把预处理 → ONNX 推理 → 解码/NMS → 后处理封成统一接口，
换场景只换模型，业务代码不动。对照 Java：≈ `Detector` 接口 +
OpenCV DNN / Ultralytics `YOLO.predict()` / DeepLearning4J `Model.output()`。

| task | 模型（OpenCV Zoo, Apache-2.0） | 大小 | 对应原案例 |
|---|---|---|---|
| `face` | `face_detection_yunet_2026may.onnx` | 225 KB | Day09（5 关键点人脸） |
| `plate` | `license_plate_detection_lpd_yunet_2023mar.onnx` | 4.0 MB | Day21（中国车牌四角点） |
| `yolo` | `object_detection_yolox_2022nov.onnx` | 35 MB | YOLOX_s，COCO 80 类通用检测 |

模型文件较大，**不进 git**：放在 `practice/models/`，用 `--download` 或下面的命令拉取：

    python cv_onnx_detect.py --task face --list-models
    python cv_onnx_detect.py --task face --download --image Day09/images/heying.jpg
    python cv_onnx_detect.py --task yolo --image Day21/car/img/3.jpg --label-filter car --output out.jpg
"""
import argparse
import json
import logging
import os
import sys
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from itertools import product
from pathlib import Path

import cv2
import numpy as np

LOGGER = logging.getLogger("cv_onnx_detect")
MODELS_DIR = Path(__file__).parent / "models"
ZOO_BASE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"


@dataclass(frozen=True)
class ModelSpec:
    task: str
    filename: str
    url: str
    approx_mb: float
    purpose: str


MODEL_SPECS = {
    "face": ModelSpec(
        "face", "face_detection_yunet_2026may.onnx",
        f"{ZOO_BASE}/face_detection_yunet/face_detection_yunet_2026may.onnx",
        0.22, "YuNet 人脸 + 5 关键点（动态输入，适配 OpenCV 5.x）",
    ),
    "plate": ModelSpec(
        "plate", "license_plate_detection_lpd_yunet_2023mar.onnx",
        f"{ZOO_BASE}/license_plate_detection_yunet/license_plate_detection_lpd_yunet_2023mar.onnx",
        4.0, "LPD-YuNet 中国车牌 + 四角点",
    ),
    "yolo": ModelSpec(
        "yolo", "object_detection_yolox_2022nov.onnx",
        f"{ZOO_BASE}/object_detection_yolox/object_detection_yolox_2022nov.onnx",
        35.0, "YOLOX_s，COCO 80 类通用目标检测（anchor-free）",
    ),
}

COCO_CLASSES = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus",
    "train", "truck", "boat", "traffic light", "fire hydrant",
    "stop sign", "parking meter", "bench", "bird", "cat", "dog",
    "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe",
    "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat",
    "baseball glove", "skateboard", "surfboard", "tennis racket",
    "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl",
    "banana", "apple", "sandwich", "orange", "broccoli", "carrot",
    "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop",
    "mouse", "remote", "keyboard", "cell phone", "microwave",
    "oven", "toaster", "sink", "refrigerator", "book", "clock",
    "vase", "scissors", "teddy bear", "hair drier", "toothbrush",
)


@dataclass
class Detection:
    """与具体模型无关的统一检测结果（对照 Java DTO）。"""
    label: str
    score: float
    bbox: tuple          # (x1, y1, x2, y2)，已裁剪到图像范围
    points: tuple = ()   # 可选：车牌四角点 / 人脸关键点
    cls_id: int = -1

    def to_dict(self):
        return {
            "label": self.label, "score": round(self.score, 4),
            "bbox": [int(v) for v in self.bbox],
            "points": [[round(float(x), 1), round(float(y), 1)] for x, y in self.points],
            "cls_id": self.cls_id,
        }


def clamp_box(x1, y1, x2, y2, width, height):
    """把框裁到图像内，保证 x2>x1、y2>y1，避免绘制越界。"""
    x1, x2 = sorted((int(round(x1)), int(round(x2))))
    y1, y2 = sorted((int(round(y1)), int(round(y2))))
    return (max(0, min(x1, width)), max(0, min(y1, height)),
            max(0, min(x2, width)), max(0, min(y2, height)))


def resolve_model(task, model=None, models_dir=None, download=False):
    """定位模型文件；缺失时给出下载命令，download=True 时自动下载。"""
    spec = MODEL_SPECS.get(task)
    if spec is None:
        raise ValueError(f"未知任务 {task!r}（可选 {sorted(MODEL_SPECS)}）")
    path = Path(model) if model else (Path(models_dir or MODELS_DIR) / spec.filename)
    if path.is_file() and path.stat().st_size > 1024:
        return path
    if download:
        path.parent.mkdir(parents=True, exist_ok=True)
        LOGGER.info("下载模型 %s（约 %.1f MB）-> %s", spec.task, spec.approx_mb, path)
        urllib.request.urlretrieve(spec.url, path)
        if path.stat().st_size <= 1024:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"模型下载结果异常: {path}")
        return path
    raise FileNotFoundError(
        f"缺少 {task} 模型: {path}\n"
        f"  方式一：python cv_onnx_detect.py --task {task} --download ...\n"
        f"  方式二：curl -fL -o {path} {spec.url}"
    )


class OnnxDetector(ABC):
    """统一检测器接口：业务层只调 detect(bgr)，不关心底层模型。"""

    @abstractmethod
    def detect(self, bgr):
        """输入 BGR numpy 图像，返回 Detection 列表。"""

    def describe(self):
        return type(self).__name__


class YuNetFaceDetector(OnnxDetector):
    """OpenCV 内置 YuNet 人脸检测，输出 5 个关键点（双眼/鼻/两嘴角）。"""

    def __init__(self, model_path, score_threshold=0.9, nms_threshold=0.3, top_k=5000):
        creator = getattr(cv2, "FaceDetectorYN_create", None)
        if creator is None:
            creator = cv2.FaceDetectorYN.create
        self.detector = creator(str(model_path), "", (320, 320),
                                score_threshold, nms_threshold, top_k)
        if self.detector is None:
            raise RuntimeError(f"YuNet 模型加载失败: {model_path}")

    def detect(self, bgr):
        h, w = bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(bgr)
        if faces is None or len(faces) == 0:
            return []
        out = []
        for row in faces:
            x, y, bw, bh = (float(v) for v in row[:4])
            landmarks = tuple((float(row[i]), float(row[i + 1])) for i in range(4, 14, 2))
            box = clamp_box(x, y, x + bw, y + bh, w, h)
            out.append(Detection("face", float(row[14]), box, landmarks))
        return out


class LpdYuNetPlateDetector(OnnxDetector):
    """LPD-YuNet 车牌检测：多尺度 prior box 解码四角点 + NMS。

    相比 Day21 的 HSV 蓝色阈值，深度学习模型直接回归车牌四个角点，
    不依赖车牌颜色/光照，也不怕背景里出现蓝色物体。
    """
    MIN_SIZES = ([10, 16, 24], [32, 48], [64, 96], [128, 192, 256])
    STRIDES = (8, 16, 32, 64)
    VARIANCE = (0.1, 0.2)
    OUTPUT_NAMES = ["loc", "conf", "iou"]

    def __init__(self, model_path, score_threshold=0.9, nms_threshold=0.3,
                 top_k=5000, keep_top_k=750):
        self.net = cv2.dnn.readNet(str(model_path))
        if self.net.empty():
            raise RuntimeError(f"LPD-YuNet 模型加载失败: {model_path}")
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        self.top_k = top_k
        self.keep_top_k = keep_top_k
        self.input_size = (320, 240)
        self.priors = self.generate_priors(*self.input_size)

    @classmethod
    def generate_priors(cls, width, height):
        """按 4 个特征图尺度生成归一化 prior box（cx, cy, sx, sy）。"""
        f2 = (int(int((height + 1) / 2) / 2), int(int((width + 1) / 2) / 2))
        f3 = (int(f2[0] / 2), int(f2[1] / 2))
        f4 = (int(f3[0] / 2), int(f3[1] / 2))
        f5 = (int(f4[0] / 2), int(f4[1] / 2))
        fmaps = (f3, f4, f5, (int(f5[0] / 2), int(f5[1] / 2)))
        priors = []
        for (fh, fw), min_sizes, stride in zip(fmaps, cls.MIN_SIZES, cls.STRIDES):
            for i, j in product(range(fh), range(fw)):
                for min_size in min_sizes:
                    priors.append(((j + 0.5) * stride / width,
                                   (i + 0.5) * stride / height,
                                   min_size / width, min_size / height))
        return np.asarray(priors, dtype=np.float32)

    def decode(self, outputs, width, height):
        """把网络原始输出解码为 (N, 9)：4 个角点的 8 坐标 + 综合置信度。"""
        loc, conf, iou = outputs
        scores = np.sqrt(np.clip(conf[:, 1], 0.0, 1.0) * np.clip(iou[:, 0], 0.0, 1.0))
        scale = np.array([width, height], dtype=np.float32)
        center = self.priors[:, :2]
        size = self.priors[:, 2:4] * self.VARIANCE[0]
        corners = []
        for a, b in ((4, 6), (6, 8), (10, 12), (12, 14)):
            corners.append((center + loc[:, a:b] * size) * scale)
        return np.hstack((*corners, scores[:, None]))

    def detect(self, bgr):
        h, w = bgr.shape[:2]
        self.input_size = (w, h)
        self.priors = self.generate_priors(w, h)
        self.net.setInput(cv2.dnn.blobFromImage(bgr))
        outputs = self.net.forward(self.OUTPUT_NAMES)
        dets = self.decode(outputs, w, h)
        if len(dets) == 0:
            return []
        # 用前两个角点组成的矩形做 NMS，保留完整四角点
        nms_boxes = np.hstack((dets[:, 0:2], dets[:, 2:4])).tolist()
        keep = cv2.dnn.NMSBoxes(nms_boxes, dets[:, -1].tolist(),
                                self.score_threshold, self.nms_threshold,
                                top_k=self.top_k)
        keep = np.asarray(keep, dtype=int).ravel() if len(keep) else []
        out = []
        for idx in keep[:self.keep_top_k]:
            row = dets[idx]
            pts = tuple((float(row[i]), float(row[i + 1])) for i in range(0, 8, 2))
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            bbox = clamp_box(min(xs), min(ys), max(xs), max(ys), w, h)
            clipped_pts = tuple((max(0, min(w, x)), max(0, min(h, y))) for x, y in pts)
            out.append(Detection("plate", float(row[-1]), bbox, clipped_pts))
        return out


def letterbox_rgb(bgr, target=640, pad_value=114.0):
    """YOLO 系列标准 letterbox：等比缩放 + 右下补灰，返回 (RGB float 图, scale)。"""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
    h, w = rgb.shape[:2]
    ratio = min(target / h, target / w)
    resized = cv2.resize(rgb, (int(w * ratio), int(h * ratio)), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((target, target, 3), pad_value, dtype=np.float32)
    canvas[:resized.shape[0], :resized.shape[1]] = resized
    return canvas, ratio


class YoloXDetector(OnnxDetector):
    """YOLOX_s anchor-free 通用检测（COCO 80 类）。

    与 YOLOv5/v8 的差别：不需要手工定义 anchor 宽高，网格中心直接回归框的
    (cx, cy, w, h)，解耦分类头与回归头；后用 NMSBoxesBatched 按类别抑制。
    """
    STRIDES = (8, 16, 32)

    def __init__(self, model_path, confidence=0.5, nms=0.5, obj_threshold=0.5,
                 input_size=640, classes=None):
        self.net = cv2.dnn.readNet(str(model_path))
        if self.net.empty():
            raise RuntimeError(f"YOLOX 模型加载失败: {model_path}")
        self.confidence = confidence
        self.nms = nms
        self.obj_threshold = obj_threshold
        self.input_size = input_size
        self.classes = tuple(classes or COCO_CLASSES)
        self.grids, self.expanded_strides = self._build_grids(input_size)

    @classmethod
    def _build_grids(cls, size):
        grids, strides = [], []
        for stride in cls.STRIDES:
            cells = size // stride
            xv, yv = np.meshgrid(np.arange(cells), np.arange(cells))
            grids.append(np.stack((xv, yv), axis=2).reshape(1, -1, 2))
            strides.append(np.full((1, cells * cells, 1), stride, dtype=np.float32))
        return np.concatenate(grids, axis=1), np.concatenate(strides, axis=1)

    def decode(self, raw, ratio, width, height):
        """把 (1, 8400, 85) 原始输出解码为原图坐标的 Detection 列表。"""
        pred = np.array(raw[0], dtype=np.float32, copy=True)
        pred[:, :2] = (pred[:, :2] + self.grids) * self.expanded_strides
        pred[:, 2:4] = np.exp(np.clip(pred[:, 2:4], -10, 10)) * self.expanded_strides
        obj = pred[:, 4]
        scores = obj[:, None] * pred[:, 5:]
        scores[obj < self.obj_threshold] = 0.0
        max_scores = np.amax(scores, axis=1)
        cls_ids = np.argmax(scores, axis=1)
        keep = np.asarray(
            cv2.dnn.NMSBoxesBatched(pred[:, :4].tolist(), max_scores.tolist(),
                                    cls_ids.tolist(), self.confidence, self.nms),
            dtype=int,
        ).ravel()
        out = []
        for idx in keep:
            cx, cy, bw, bh = pred[idx, :4] / ratio
            x1, y1 = cx - bw / 2, cy - bh / 2
            cls_id = int(cls_ids[idx])
            label = self.classes[cls_id] if cls_id < len(self.classes) else str(cls_id)
            out.append(Detection(label, float(max_scores[idx]),
                                 clamp_box(x1, y1, x1 + bw, y1 + bh, width, height),
                                 cls_id=cls_id))
        return out

    def detect(self, bgr):
        # 重要：OpenCV Zoo 导出的 YOLOX ONNX 已在图内融合 /255 与 mean/std 归一化；
        # 这里直接喂 RGB(0~255) 的 letterbox 结果。若再手动归一化，最高分从 0.92 掉到 0.13。
        rgb, ratio = letterbox_rgb(bgr, self.input_size)
        blob = rgb.transpose(2, 0, 1)[None, ...]
        self.net.setInput(np.ascontiguousarray(blob))
        raw = self.net.forward()
        return self.decode(raw, ratio, bgr.shape[1], bgr.shape[0])


def build_detector(task, model=None, models_dir=None, download=False, **kwargs):
    """检测器工厂：task -> 具体 OnnxDetector 子类（对照 Java 简单工厂）。"""
    path = resolve_model(task, model, models_dir, download)
    if task == "face":
        return YuNetFaceDetector(path, **kwargs)
    if task == "plate":
        return LpdYuNetPlateDetector(path, **kwargs)
    if task == "yolo":
        return YoloXDetector(path, **kwargs)
    raise ValueError(f"未知任务: {task}")


def draw_detections(bgr, detections, label_filter=None):
    """在原图副本上画框/多边形、类别与分数；不修改输入数组。"""
    canvas = bgr.copy()
    allowed = set(label_filter) if label_filter else None
    for det in detections:
        if allowed and det.label not in allowed:
            continue
        color = (0, 220, 0) if det.label == "face" else (
            (0, 165, 255) if det.label == "plate" else (255, 160, 0))
        if len(det.points) >= 4 and det.label == "plate":
            pts = np.asarray(det.points[:4], dtype=np.int32).reshape((-1, 1, 2))
            cv2.polylines(canvas, [pts], True, color, 2)
        else:
            x1, y1, x2, y2 = det.bbox
            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
        for x, y in det.points[:5] if det.label == "face" else ():
            cv2.circle(canvas, (int(x), int(y)), 2, (255, 0, 255), -1)
        caption = f"{det.label} {det.score:.2f}"
        y0 = max(14, det.bbox[1])
        cv2.putText(canvas, caption, (det.bbox[0], y0),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return canvas


def build_parser():
    parser = argparse.ArgumentParser(
        prog="cv_onnx_detect", description="ONNX 现代目标检测统一 CLI（人脸/车牌/YOLO）")
    parser.add_argument("--task", choices=sorted(MODEL_SPECS), help="检测任务")
    parser.add_argument("--image", help="输入图片路径")
    parser.add_argument("--model", help="自定义 ONNX 模型路径")
    parser.add_argument("--models-dir", default=str(MODELS_DIR), help="默认模型目录")
    parser.add_argument("--download", action="store_true", help="模型不存在时自动下载")
    parser.add_argument("--list-models", action="store_true", help="列出模型及下载地址")
    parser.add_argument("--output", help="标注结果保存路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出检测结果")
    parser.add_argument("--confidence", type=float, default=None, help="置信度阈值")
    parser.add_argument("--nms", type=float, default=None, help="NMS IoU 阈值")
    parser.add_argument("--label-filter", default=None,
                        help="仅保留逗号分隔的类别，例如 car,person")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", force=True)
    if args.list_models:
        tasks = [args.task] if args.task else sorted(MODEL_SPECS)
        for t in tasks:
            spec = MODEL_SPECS[t]
            print(f"{spec.task}: {spec.filename} (~{spec.approx_mb} MB)\n"
                  f"  用途: {spec.purpose}\n  下载: {spec.url}")
        return 0
    if not args.task or not args.image:
        LOGGER.error("必须指定 --task 和 --image（或用 --list-models 查看模型）")
        return 2
    bgr = cv2.imread(args.image)
    if bgr is None:
        LOGGER.error("图片无法读取: %s", args.image)
        return 1
    kwargs = {}
    if args.confidence is not None:
        kwargs["score_threshold" if args.task != "yolo" else "confidence"] = args.confidence
    if args.nms is not None:
        kwargs["nms_threshold" if args.task != "yolo" else "nms"] = args.nms
    detector = build_detector(args.task, args.model, args.models_dir, args.download, **kwargs)
    dets = detector.detect(bgr)
    allowed = [x.strip() for x in args.label_filter.split(",") if x.strip()] if args.label_filter else None
    if allowed:
        dets = [d for d in dets if d.label in allowed]
    if args.json:
        print(json.dumps({"task": args.task, "image": args.image,
                          "detector": detector.describe(),
                          "count": len(dets), "detections": [d.to_dict() for d in dets]},
                         ensure_ascii=False, indent=2))
    else:
        print(f"{detector.describe()} -> {len(dets)} 个目标:")
        for d in dets:
            print(f"  {d.label:<12} {d.score:.3f}  bbox={d.bbox}")
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out), draw_detections(bgr, dets, allowed))
        print(f"已保存标注图 -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
