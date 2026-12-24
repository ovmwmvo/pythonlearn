"""PaddleOCR PP-OCRv4 文本检测 + 识别（第 11 周）：ONNX 推理，零重型依赖。

为什么不用 `pip install paddleocr`：
- Python 3.14 没有官方 paddlepaddle wheel；
- paddleocr 3.x 会顺带安装 opencv-contrib-python 4.10 与 numpy 2.3，
  覆盖本练习环境已验证的 OpenCV 5.1 / NumPy 2.5（会破坏前两周的 ONNX 检测器）。

因此直接使用 PaddleOCR 官方模型经 RapidOCR 导出的 Apache-2.0 ONNX 权重，
用 `cv2.dnn` 完成与 PaddleOCR 相同的两阶段流程：
    DBNet 文本检测 → 四点透视校正 → SVTR/CTC 文本识别

| 文件 | 大小 | 来源 |
|---|---|---|
| `ch_PP-OCRv4_det_infer.onnx` | 4.6 MB | SWHL/RapidOCR (Apache-2.0, 源自 PaddleOCR) |
| `ch_PP-OCRv4_rec_infer.onnx` | 10.4 MB | 同上 |
| `ch_PP-OCR_keys_v1.txt` | 26 KB | PaddleOCR release/2.8 字符字典（6623 字符） |

**CTC 字符表对齐（踩坑记录）**：rec 模型最后一层输出 6625 类，而字典只有 6623 行。
实测 blank 在索引 0，字符表实际为 `[""] + keys(6623) + [""]`：
若直接用 keys 索引会整体错位一位，把「黑E·99999」解成「霰懦：旺旺旺旺旺」。
对照 Java：≈ `PaddleOCR.predict()` 拆成 `TextDetector` + `TextRecognizer` 两个可单独测试的服务。
"""
import argparse
import json
import logging
import sys
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

LOGGER = logging.getLogger("ppocr_ocr")
MODELS_DIR = Path(__file__).parent / "models"
HF_RAPID = "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4"
KEYS_URL = ("https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/"
            "release/2.8/ppocr/utils/ppocr_keys_v1.txt")

OCR_SPECS = (
    ("ch_PP-OCRv4_det_infer.onnx", f"{HF_RAPID}/ch_PP-OCRv4_det_infer.onnx", 4.6),
    ("ch_PP-OCRv4_rec_infer.onnx", f"{HF_RAPID}/ch_PP-OCRv4_rec_infer.onnx", 10.4),
    ("ch_PP-OCR_keys_v1.txt", KEYS_URL, 0.03),
)


@dataclass
class TextBox:
    """检测到的一个文本区域（四点按 tl, tr, br, bl 排序）。"""
    polygon: tuple
    score: float

    @property
    def bbox(self):
        xs = [p[0] for p in self.polygon]
        ys = [p[1] for p in self.polygon]
        return (int(max(0, min(xs))), int(max(0, min(ys))),
                int(max(xs)), int(max(ys)))


@dataclass
class OcrResult:
    text: str
    score: float
    polygon: tuple

    @property
    def bbox(self):
        xs = [p[0] for p in self.polygon]
        ys = [p[1] for p in self.polygon]
        return (int(max(0, min(xs))), int(max(0, min(ys))),
                int(max(xs)), int(max(ys)))

    def to_dict(self):
        return {"text": self.text, "score": round(self.score, 4),
                "bbox": list(self.bbox),
                "polygon": [[round(float(x), 1), round(float(y), 1)] for x, y in self.polygon]}


def resolve_ocr_models(models_dir=None, download=False):
    """返回 (det_path, rec_path, keys_path)，缺文件时给下载命令或自动下载。"""
    root = Path(models_dir or MODELS_DIR)
    paths = [root / name for name, _, _ in OCR_SPECS]
    missing = [p for p in paths if not p.is_file() or p.stat().st_size < 1024]
    if missing and download:
        root.mkdir(parents=True, exist_ok=True)
        for (name, url, _), path in zip(OCR_SPECS, paths):
            if path in missing:
                LOGGER.info("下载 %s -> %s", url, path)
                urllib.request.urlretrieve(url, path)
                if path.stat().st_size < 1024:
                    path.unlink(missing_ok=True)
                    raise RuntimeError(f"下载结果异常: {path}")
        return tuple(paths)
    if missing:
        cmds = "\n".join(f"  curl -fL -o {p} {url}"
                         for (_, url, _), p in zip(OCR_SPECS, paths) if p in missing)
        raise FileNotFoundError("缺少 PP-OCRv4 模型/字典，可执行 --download 或：\n" + cmds)
    return tuple(paths)


def load_charset(path):
    """构造 CTC 字符表：blank 在 0，末尾补一个保留位，共 6625 类。"""
    keys = Path(path).read_text(encoding="utf-8").splitlines()
    return [""] + keys + [""]


def ctc_greedy_decode(indices, probs, charset, blank=0):
    """CTC greedy：先合并连续相同索引，再去掉 blank，返回 (文本, 平均置信度)。"""
    chars, confs = [], []
    prev = None
    for idx, prob in zip(indices, probs):
        idx = int(idx)
        if idx == prev:
            continue
        prev = idx
        if idx != blank and 0 <= idx < len(charset) and charset[idx]:
            chars.append(charset[idx])
            confs.append(float(prob))
    return "".join(chars), (sum(confs) / len(confs) if confs else 0.0)


def sort_quad(points):
    """把任意顺序的四点排序为 tl, tr, br, bl（对照 cv_plate_locator 的排序思路）。"""
    pts = [tuple(map(float, p)) for p in points]
    if len(pts) != 4:
        raise ValueError(f"需要 4 个顶点，实际 {len(pts)} 个")
    # PP-OCR 标准排序：x+y 最小是 tl、最大是 br；剩下两点 x 较小的是 bl、较大的是 tr
    s = sorted(pts, key=lambda p: p[0] + p[1])
    tl, br = s[0], s[3]
    bl, tr = sorted(s[1:3], key=lambda p: p[0])
    return (tl, tr, br, bl)


def warp_quad(bgr, quad, min_height=48):
    """按四点做透视变换拉正，供识别模型使用。"""
    tl, tr, br, bl = sort_quad(quad)
    width = max(32, int(round(max(np.linalg.norm(np.subtract(tr, tl)),
                                 np.linalg.norm(np.subtract(br, bl))))))
    height = max(min_height, int(round(max(np.linalg.norm(np.subtract(bl, tl)),
                                          np.linalg.norm(np.subtract(br, tr))))))
    src = np.float32([tl, tr, br, bl])
    dst = np.float32([(0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)])
    matrix = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(bgr, matrix, (width, height), borderValue=(255, 255, 255))


class PpocrTextDetector:
    """PP-OCRv4 DBNet 文本检测：等比例缩放 → 概率图 → 轮廓 → unclip 四点框。"""

    def __init__(self, model_path, limit_side_len=960, box_thresh=0.5,
                 binary_thresh=0.3, unclip_ratio=1.6, min_box_size=6):
        self.net = cv2.dnn.readNet(str(model_path))
        if self.net.empty():
            raise RuntimeError(f"PP-OCR det 模型加载失败: {model_path}")
        self.limit_side_len = limit_side_len
        self.box_thresh = box_thresh
        self.binary_thresh = binary_thresh
        self.unclip_ratio = unclip_ratio
        self.min_box_size = min_box_size
        self.out_name = self.net.getUnconnectedOutLayersNames()[0]

    def detect(self, bgr):
        h, w = bgr.shape[:2]
        ratio = min(self.limit_side_len / max(h, w), 1.0)
        rw = max(32, int(w * ratio) // 32 * 32)
        rh = max(32, int(h * ratio) // 32 * 32)
        rgb = cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), (rw, rh)).astype(np.float32)
        blob = ((rgb / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None, ...]
        self.net.setInput(np.ascontiguousarray(blob))
        prob = self.net.forward(self.out_name)[0, 0]
        binary = (prob > self.binary_thresh).astype(np.uint8) * 255
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            peri = cv2.arcLength(cnt, True)
            if area < 16 or peri <= 0:
                continue
            rect = cv2.minAreaRect(cnt)
            rw_box, rh_box = rect[1]
            if min(rw_box, rh_box) < self.min_box_size / ratio:
                continue
            x, y, bw, bh = cv2.boundingRect(cnt)
            score = float(prob[y:y + bh, x:x + bw].max())
            if score < self.box_thresh:
                continue
            # unclip：按 PP-OCR 的 area*ratio/perimeter 估算外扩距离，
            # 直接沿 minAreaRect 四顶点相对中心的径向扩张（不重算角度，避免 ±90° 翻转）
            offset = area * self.unclip_ratio / peri
            corners = cv2.boxPoints(rect).astype(np.float32)
            center = corners.mean(axis=0)
            vec = corners - center
            dist = np.linalg.norm(vec, axis=1, keepdims=True)
            expanded = center + vec * (1.0 + offset / np.maximum(dist, 1e-3))
            boxes.append(TextBox(sort_quad(expanded / ratio), score))
        return sorted(boxes, key=lambda b: (b.bbox[1] // 10, b.bbox[0]))

    @staticmethod
    def crop(bgr, text_box, min_height=48):
        return warp_quad(bgr, text_box.polygon, min_height)


class PpocrTextRecognizer:
    """PP-OCRv4 文本识别：高度 48 等比缩放 + 补边 → 前向 → CTC greedy 解码。"""

    def __init__(self, model_path, keys_path, rec_height=48, rec_width=320, min_score=0.0):
        self.net = cv2.dnn.readNet(str(model_path))
        if self.net.empty():
            raise RuntimeError(f"PP-OCR rec 模型加载失败: {model_path}")
        self.charset = load_charset(keys_path)
        self.rec_height = rec_height
        self.rec_width = rec_width
        self.min_score = min_score
        self.out_name = self.net.getUnconnectedOutLayersNames()[0]

    def recognize_crop(self, crop):
        h, w = crop.shape[:2]
        if h == 0 or w == 0:
            return "", 0.0
        new_w = min(self.rec_width, max(8, int(round(w * self.rec_height / h))))
        rgb = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB),
                         (new_w, self.rec_height), interpolation=cv2.INTER_CUBIC).astype(np.float32)
        canvas = np.zeros((self.rec_height, self.rec_width, 3), dtype=np.float32)
        canvas[:, :new_w] = rgb
        blob = ((canvas / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None, ...]
        self.net.setInput(np.ascontiguousarray(blob))
        probs = self.net.forward(self.out_name)[0]
        indices = probs.argmax(axis=1)
        confs = probs.max(axis=1)
        text, score = ctc_greedy_decode(indices, confs, self.charset)
        return (text, score) if score >= self.min_score else ("", score)


class PpocrPipeline:
    """PaddleOCR 两段式流水线：检测 + 逐框识别。"""

    def __init__(self, det_model, rec_model, keys_path, **kwargs):
        self.detector = PpocrTextDetector(det_model, **kwargs)
        self.recognizer = PpocrTextRecognizer(rec_model, keys_path)

    def recognize(self, bgr, min_score=0.5):
        results = []
        for box in self.detector.detect(bgr):
            crop = self.detector.crop(bgr, box)
            text, score = self.recognizer.recognize_crop(crop)
            if text and score >= min_score:
                results.append(OcrResult(text, score, box.polygon))
        return results


def draw_ocr(bgr, results):
    """在原图副本上画文字框与识别文本（中文用 PIL 字体，缺失时退化为英文）。"""
    canvas = bgr.copy()
    for item in results:
        pts = np.asarray(item.polygon, dtype=np.int32).reshape((-1, 1, 2))
        cv2.polylines(canvas, [pts], True, (0, 200, 255), 2)
        x, y, _, _ = item.bbox
        try:
            from PIL import Image, ImageDraw, ImageFont
            font_path = Path("C:/Windows/Fonts/msyh.ttc")
            font = ImageFont.truetype(str(font_path), 16) if font_path.is_file() else ImageFont.load_default()
            pil = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
            ImageDraw.Draw(pil).text((x, max(0, y - 20)),
                                     f"{item.text} {item.score:.2f}",
                                     font=font, fill=(255, 0, 0))
            canvas = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)
        except ImportError:
            cv2.putText(canvas, f"{item.text} {item.score:.2f}", (x, max(16, y - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
    return canvas


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ppocr_ocr", description="PP-OCRv4 文本检测与识别")
    parser.add_argument("--image", required=True)
    parser.add_argument("--models-dir", default=str(MODELS_DIR))
    parser.add_argument("--download", action="store_true", help="缺少模型时自动下载")
    parser.add_argument("--output", help="标注结果保存路径")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--min-score", type=float, default=0.5)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        force=True)
    bgr = cv2.imread(args.image)
    if bgr is None:
        LOGGER.error("图片无法读取: %s", args.image)
        return 1
    det_path, rec_path, keys_path = resolve_ocr_models(args.models_dir, args.download)
    pipeline = PpocrPipeline(det_path, rec_path, keys_path)
    results = pipeline.recognize(bgr, min_score=args.min_score)
    if args.json:
        print(json.dumps({"count": len(results), "results": [r.to_dict() for r in results]},
                         ensure_ascii=False, indent=2))
    else:
        print(f"识别到 {len(results)} 处文字:")
        for r in results:
            print(f"  {r.text:<24} {r.score:.3f}  bbox={r.bbox}")
    if args.output:
        cv2.imwrite(args.output, draw_ocr(bgr, results))
        print(f"已保存标注图 -> {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
