"""车牌识别 → 通行台账桥接层（第 12 周）。

把第 11 周的 `plate_ocr_pipeline.PlateOcrPipeline` 与 `bookctl` 的持久化层接起来：

    图片 / 目录
      └─ capture_paths() → 车牌检测 + 透视拉正 + PP-OCRv4 识别
          └─ PlatePassage dataclass → PassageStore / MysqlPassageStore

延迟导入 cv2 / plate_ocr_pipeline：只查台账（bookctl plate-list / stats）的
用户无需安装 OpenCV 或下载 ONNX 模型。
"""
import json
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
                  now=None, source="ocr", direction=""):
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
                direction=direction,
            ))
            LOGGER.info("识别 %s -> %s (rec=%.3f det=%.3f)",
                        path.name, plate_no, r.text_score, r.det_score)
    return passages


def record_paths(inputs, store, camera="", min_text_score=0.3,
                 pipeline=None, now=None, direction=""):
    """识别并写入台账，返回实际入库/更新的记录列表。"""
    passages = capture_paths(inputs, camera=camera,
                             min_text_score=min_text_score,
                             pipeline=pipeline, now=now, direction=direction)
    if passages:
        store.upsert_many(passages)
    return passages


class PlateWatcher:
    """增量巡检卡口截图目录：只识别新文件或内容变过的文件。

    状态以 `路径 -> (文件大小, mtime_ns)` 记录，默认仅在内存中；
    传 `state_path` 可落盘为 JSON，巡检服务重启后也不必重扫历史图片。
    未识别出车牌的图片同样记为已处理，避免空图每轮重复消耗 ONNX 推理。
    进程重启后若状态丢失，台账的 (plate_no, camera, image_path) 幂等键仍保证不重复记账。
    """

    def __init__(self, camera="", min_text_score=0.3, pipeline=None,
                 state_path=None, direction=""):
        self.camera = camera
        self.min_text_score = min_text_score
        self.direction = direction
        self._pipeline = pipeline
        self.state_path = Path(state_path) if state_path else None
        self.seen = self._load_state()
        self.last_scan = {"processed": 0, "recorded": 0}

    def _load_state(self):
        if self.state_path is None or not self.state_path.exists():
            return {}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            return {k: (int(v[0]), int(v[1])) for k, v in raw.items()}
        except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
            LOGGER.warning("巡检状态文件损坏，忽略并重新开始: %s (%s)", self.state_path, exc)
            return {}

    def _save_state(self):
        if self.state_path is not None:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(self.seen, ensure_ascii=False, indent=2), encoding="utf-8")

    def _signature(self, path):
        st = path.stat()
        return (st.st_size, st.st_mtime_ns)

    def pending(self, inputs):
        """返回本轮需要识别的图片列表（只读，不修改状态）。"""
        return [path for path in iter_images(inputs)
                if self.seen.get(str(path.resolve())) != self._signature(path)]

    def scan(self, inputs, store):
        """巡检并入库，返回本轮新增的 PlatePassage 列表。

        状态在识别成功后才刷新；若本轮抛异常，文件留待下一轮重试。
        """
        todo = self.pending(inputs)
        self.last_scan = {"processed": len(todo), "recorded": 0}
        if not todo:
            self._save_state()
            return []
        if self._pipeline is None:
            import plate_ocr_pipeline
            self._pipeline = plate_ocr_pipeline.PlateOcrPipeline()
        passages = capture_paths(todo, camera=self.camera,
                                 min_text_score=self.min_text_score,
                                 pipeline=self._pipeline, direction=self.direction)
        if passages:
            store.upsert_many(passages)
        for path in todo:
            self.seen[str(path.resolve())] = self._signature(path)
        self.last_scan["recorded"] = len(passages)
        self._save_state()
        return passages
