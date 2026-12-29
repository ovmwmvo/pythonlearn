"""卡口设备健康监控（第 17 周）：按卡口统计抓拍活跃度与识别质量。

复用 `alert_notify.Alert` / `Notifier` 把异常（长时间无抓拍、低分率骤升、
卡口未标注）转换成告警，与 `plate-alert` 共用 Webhook / 邮件 / 日志通道。
"""
from dataclasses import asdict, dataclass
from datetime import datetime

import alert_notify as an

CAMERA_UNKNOWN = "(未标注)"


@dataclass
class CameraHealth:
    camera: str
    total: int
    unique_plates: int
    avg_rec_score: float
    low_score_count: int
    low_score_rate: float
    last_seen: str
    silence_hours: float
    status: str                 # ok / warning / critical
    issues: list

    def to_dict(self):
        return asdict(self)


def _parse_ts(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def build_health_report(rows, now=None, silence_threshold_hours=24.0,
                        low_score=0.7, low_score_rate=0.5, min_passages=3):
    """按卡口聚合健康指标。

    - 静默超过 `silence_threshold_hours` → critical `camera_silence`（疑似设备离线）
    - 样本 >= `min_passages` 且低分率 > `low_score_rate` → warning `low_recognition_quality`
      （镜头脏污、角度偏移或光照问题）
    - 未标注卡口的记录 → warning `unlabeled_camera`
    """
    if now is None:
        now = datetime.now()
    elif isinstance(now, str):
        now = _parse_ts(now) or datetime.now()

    groups = {}
    for r in rows:
        cam = r.get("camera") or CAMERA_UNKNOWN
        groups.setdefault(cam, []).append(r)

    cameras = []
    for cam, items in groups.items():
        scores = [float(x.get("rec_score") or 0) for x in items]
        low = sum(1 for s in scores if s < low_score)
        rate = round(low / len(scores), 4)
        parsed = [(_parse_ts(x.get("passed_at")), x.get("passed_at") or "") for x in items]
        valid = [t for t, _ in parsed if t]
        last_dt = max(valid) if valid else None
        last_seen = max((s for _, s in parsed), default="")
        silence = round((now - last_dt).total_seconds() / 3600, 2) if last_dt else None
        issues = []
        if silence is not None and silence > silence_threshold_hours:
            issues.append({"reason": "camera_silence", "severity": "critical",
                           "detail": f"静默 {silence}h（阈值 {silence_threshold_hours}h）"})
        if len(items) >= min_passages and rate >= low_score_rate:
            issues.append({"reason": "low_recognition_quality", "severity": "warning",
                           "detail": f"低分率 {rate:.0%} > {low_score_rate:.0%}（{low}/{len(items)}）"})
        if cam == CAMERA_UNKNOWN:
            issues.append({"reason": "unlabeled_camera", "severity": "warning",
                           "detail": "存在未标注卡口的抓拍记录"})
        status = ("critical" if any(i["severity"] == "critical" for i in issues)
                  else "warning" if issues else "ok")
        cameras.append(CameraHealth(
            camera=cam, total=len(items),
            unique_plates=len({x.get("plate_no", "") for x in items}),
            avg_rec_score=round(sum(scores) / len(scores), 4),
            low_score_count=low, low_score_rate=rate,
            last_seen=last_seen, silence_hours=silence,
            status=status, issues=issues,
        ))
    cameras.sort(key=lambda c: ({"critical": 0, "warning": 1, "ok": 2}[c.status], c.camera))
    statuses = [c.status for c in cameras]
    return {
        "cameras": [c.to_dict() for c in cameras],
        "summary": {
            "total_cameras": len(cameras),
            "healthy": statuses.count("ok"),
            "warning": statuses.count("warning"),
            "critical": statuses.count("critical"),
            "total_passages": sum(c.total for c in cameras),
        },
    }


def health_to_alerts(report, detected_at=""):
    """把健康报告里的 issues 转成统一 Alert 列表。"""
    alerts = []
    for cam in report["cameras"]:
        for issue in cam["issues"]:
            alerts.append(an.Alert(
                plate_no="",
                reason=issue["reason"],
                severity=issue["severity"],
                from_camera=cam["camera"],
                to_camera="",
                detected_at=detected_at,
                message=f"{an.reason_text(issue['reason'])}：{cam['camera']} {issue['detail']}",
            ))
    return alerts
