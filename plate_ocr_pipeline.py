"""检测 + 识别闭环（第 11 周）：LPD-YuNet 定位车牌 → 透视拉正 → PP-OCRv4 识别字符。

把第 10 周的 `cv_onnx_detect.LpdYuNetPlateDetector` 与本周的
`ppocr_ocr.PpocrTextRecognizer` 串成一条生产级流水线：

    BGR 图像
      ├─ 模式 plate：LPD-YuNet 四角点 → warpPerspective 拉正 → PP-OCRv4 CTC 识别车牌号
      ├─ 模式 ocr  ：PP-OCRv4 DBNet 文本框 → 拉正 → PP-OCRv4 CTC 识别通用中英文
      └─ 模式 both ：两条链路并行输出，便于对照检测质量

真机对照（`Day21/car/img/3.jpg`，蓝牌「黑E·99999」）：
- 通用 DBNet → rec：检出「里E·9999」（0.802），首字与末位有损；
- 专用车牌检测 → 拉正 → rec：检出「黑E·99999」，四角点贴合车牌边缘。
这正是「专用检测器 + 通用识别器」比端到端通用 OCR 更准的典型案例。

用法：
    python plate_ocr_pipeline.py --mode plate --image Day21/car/img/3.jpg --download
    python plate_ocr_pipeline.py --mode both --image Day21/car/img/0.jpg --json --output out.jpg
"""
import argparse
import json
import logging
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

import cv_onnx_detect as det_lib
import ppocr_ocr as ocr_lib

LOGGER = logging.getLogger("plate_ocr_pipeline")


@dataclass
class PlateOcrResult:
    text: str
    text_score: float
    det_score: float
    plate_bbox: tuple
    plate_points: tuple

    def to_dict(self):
        return {
            "text": self.text,
            "text_score": round(self.text_score, 4),
            "det_score": round(self.det_score, 4),
            "plate_bbox": [int(v) for v in self.plate_bbox],
            "plate_points": [[round(float(x), 1), round(float(y), 1)]
                             for x, y in self.plate_points],
        }


class PlateOcrPipeline:
    """车牌检测 + 识别闭环；模型路径可注入，便于测试替换。"""

    def __init__(self, plate_detector=None, text_recognizer=None,
                 models_dir=None, download=False):
        self.plate_detector = plate_detector or det_lib.LpdYuNetPlateDetector(
            det_lib.resolve_model("plate", models_dir=models_dir, download=download)
        )
        if text_recognizer is None:
            _, rec_path, keys_path = ocr_lib.resolve_ocr_models(models_dir, download)
            text_recognizer = ocr_lib.PpocrTextRecognizer(rec_path, keys_path)
        self.text_recognizer = text_recognizer

    def run(self, bgr, min_text_score=0.0):
        results = []
        for det in self.plate_detector.detect(bgr):
            quad = ocr_lib.sort_quad(det.points)
            crop = ocr_lib.warp_quad(bgr, quad, min_height=48)
            text, score = self.text_recognizer.recognize_crop(crop)
            results.append(PlateOcrResult(text, score, det.score, det.bbox, quad))
        return [r for r in results if r.text_score >= min_text_score]


def draw_plate_results(bgr, plates, ocrs=None):
    """画车牌四角点与文字；中文通过 PIL 系统字体渲染。"""
    canvas = bgr.copy()
    for p in plates:
        pts = np.asarray(p.plate_points, dtype=np.int32).reshape((-1, 1, 2))
        cv2.polylines(canvas, [pts], True, (0, 180, 255), 2)
        x, y, _, _ = p.plate_bbox
        label = f"{p.text} {p.text_score:.2f}" if p.text else f"plate {p.det_score:.2f}"
        try:
            from PIL import Image, ImageDraw, ImageFont
            font_file = Path("C:/Windows/Fonts/msyh.ttc")
            font = ImageFont.truetype(str(font_file), 18) if font_file.is_file() else ImageFont.load_default()
            pil = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
            ImageDraw.Draw(pil).text((x, max(0, y - 24)), label, font=font, fill=(255, 0, 0))
            canvas = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)
        except ImportError:
            cv2.putText(canvas, label, (x, max(18, y - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    for item in ocrs or []:
        pts = np.asarray(item.polygon, dtype=np.int32).reshape((-1, 1, 2))
        cv2.polylines(canvas, [pts], True, (0, 220, 0), 2)
    return canvas


def build_parser():
    parser = argparse.ArgumentParser(
        prog="plate_ocr_pipeline", description="车牌检测+识别闭环与通用 OCR 对照")
    parser.add_argument("--mode", choices=["plate", "ocr", "both"], default="plate")
    parser.add_argument("--image", required=True)
    parser.add_argument("--models-dir", default=str(ocr_lib.MODELS_DIR))
    parser.add_argument("--download", action="store_true", help="缺少模型时自动下载")
    parser.add_argument("--min-text-score", type=float, default=0.0)
    parser.add_argument("--output", help="标注图保存路径")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        force=True)
    bgr = cv2.imread(args.image)
    if bgr is None:
        LOGGER.error("图片无法读取: %s", args.image)
        return 1

    plates, ocrs = [], []
    if args.mode in ("plate", "both"):
        plates = PlateOcrPipeline(models_dir=args.models_dir,
                                  download=args.download).run(bgr, args.min_text_score)
    if args.mode in ("ocr", "both"):
        det_path, rec_path, keys_path = ocr_lib.resolve_ocr_models(args.models_dir, args.download)
        ocrs = ocr_lib.PpocrPipeline(det_path, rec_path, keys_path).recognize(bgr)

    if args.json:
        print(json.dumps({
            "mode": args.mode, "image": args.image,
            "plates": [p.to_dict() for p in plates],
            "ocr": [o.to_dict() for o in ocrs],
        }, ensure_ascii=False, indent=2))
    else:
        print(f"车牌闭环 ({len(plates)}):")
        for p in plates:
            print(f"  {p.text or '(未识别)':<16} 识别={p.text_score:.3f} "
                  f"检测={p.det_score:.3f} bbox={p.plate_bbox}")
        if args.mode in ("ocr", "both"):
            print(f"通用 PP-OCR ({len(ocrs)}):")
            for o in ocrs:
                print(f"  {o.text:<24} {o.score:.3f} bbox={o.bbox}")
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out), draw_plate_results(bgr, plates, ocrs))
        print(f"已保存标注图 -> {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
