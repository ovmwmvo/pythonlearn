"""车牌识别 → 通行台账桥接层（第 12 周）。

把第 11 周的 `plate_ocr_pipeline.PlateOcrPipeline` 与 `bookctl` 的持久化层接起来：

    图片 / 目录
      └─ capture_paths() → 车牌检测 + 透视拉正 + PP-OCRv4 识别
          └─ PlatePassage dataclass → PassageStore / MysqlPassageStore

延迟导入 cv2 / plate_ocr_pipeline：只查台账（bookctl plate-list / stats）的
用户无需安装 OpenCV 或下载 ONNX 模型。
"""
import logging
from datetime import datetime
from pathlib import Path

from bookctl import PlatePassage, normalize_plate

LOGGER = logging.getLogger("plate_ledger")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _imread(path):
    """读取图片；用 imdecode 兼容 Windows 中文路径。"""
    import cv2
    import numpy as np
    data = np.fromfile(str(path), dtype=np.uint8)
    bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"无法读取图片: {path}")
    return bgr


def iter_images(inputs):
    """展开文件路径与目录，返回去重后的图片 Path 列表。"""
    found = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            found.extend(sorted(f for f in p.iterdir()
                                if f.is_file() and f.suffix.lower() in IMAGE_EXTS))
        elif p.is_file():
            found.append(p)
        else:
            raise ValueError(f"路径不存在: {raw}")
    return list(dict.fromkeys(found))


def capture_paths(inputs, camera="", min_text_score=0.3, pipeline=None,
                  now=None, source="ocr"):
    """识别一批图片，返回 PlatePassage 列表（不写库，方便单独测试）。"""
    paths = iter_images(inputs)
    if not paths:
        return []
    if pipeline is None:
        import plate_ocr_pipeline
        pipeline = plate_ocr_pipeline.PlateOcrPipeline()
    stamp = now or datetime.now().isoformat(timespec="seconds")
    passages = []
    for path in paths:
        bgr = _imread(path)
        for r in pipeline.run(bgr, min_text_score=min_text_score):
            # 与 pipeline 双重过滤：即使换成自定义检测器也不会把低分噪声记进台账
            if r.text_score < min_text_score:
                continue
            plate_no = normalize_plate(r.text)
            if not plate_no:
                continue
            passages.append(PlatePassage(
                plate_no=plate_no,
                plate_display=r.text,
                rec_score=round(float(r.text_score), 4),
                det_score=round(float(r.det_score), 4),
                camera=camera,
                image_path=str(path),
                passed_at=stamp,
                source=source,
            ))
            LOGGER.info("识别 %s -> %s (rec=%.3f det=%.3f)",
                        path.name, plate_no, r.text_score, r.det_score)
    return passages


def record_paths(inputs, store, camera="", min_text_score=0.3,
                 pipeline=None, now=None):
    """识别并写入台账，返回实际入库/更新的记录列表。"""
    passages = capture_paths(inputs, camera=camera,
                             min_text_score=min_text_score,
                             pipeline=pipeline, now=now)
    if passages:
        store.upsert_many(passages)
    return passages
