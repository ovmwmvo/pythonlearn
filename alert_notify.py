"""车牌轨迹告警通知（第 16 周）：纯标准库，零新依赖。

把 `bookctl.check_trace_plausibility()` 检出的瞬移/异常转成 `Alert` 列表，
通过统一 `Notifier` 接口（对照 Java `NotificationService`）分发：

    LogNotifier       —— 默认通道，写日志，不依赖外部服务
    WebhookNotifier   —— POST JSON 到 HTTP/HTTPS Webhook（可带 Bearer token）
    EmailNotifier     —— SMTP / STARTTLS 邮件，凭据全部走环境变量

用法：
    python bookctl.py plate-alert --db ledger.db --dry-run
    ALERT_WEBHOOK_URL=https://... ALERT_WEBHOOK_TOKEN=xxx python bookctl.py plate-alert
"""
import json
import logging
import os
import smtplib
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from email.message import EmailMessage

LOGGER = logging.getLogger("alert_notify")

SEVERITY = {
    "teleport": "critical",
    "bad_interval": "critical",
    "camera_silence": "critical",
    "too_slow": "warning",
    "unknown_segment": "warning",
    "low_recognition_quality": "warning",
    "unlabeled_camera": "warning",
}

_REASON_TEXT = {
    "teleport": "瞬移/套牌嫌疑",
    "too_slow": "移动过慢",
    "bad_interval": "时间间隔异常",
    "unknown_segment": "未配置卡口距离",
    "camera_silence": "卡口长时间无抓拍",
    "low_recognition_quality": "识别质量下降",
    "unlabeled_camera": "卡口名称缺失",
}


@dataclass
class Alert:
    """一条轨迹异常告警。"""
    plate_no: str
    reason: str
    severity: str
    from_camera: str
    to_camera: str
    gap_sec: float = None
    distance_km: float = None
    speed_kmh: float = None
    detected_at: str = ""
    message: str = ""

    def to_dict(self):
        return asdict(self)


def reason_text(reason):
    return _REASON_TEXT.get(reason, reason)


def build_alerts(checks, detected_at="", plate_display=None):
    """把 `check_trace_plausibility()` 的结果转换成 Alert 列表。"""
    alerts = []
    for a in checks.get("anomalies", []):
        reason = a.get("reason", "")
        plate_no = a.get("plate_no", "")
        display = (plate_display or {}).get(plate_no, plate_no)
        speed = a.get("speed_kmh")
        distance = a.get("distance_km")
        gap = a.get("gap_sec")
        parts = [f"{_REASON_TEXT.get(reason, reason)}：{display} "
                 f"{a.get('from', '')} -> {a.get('to', '')}"]
        if distance is not None and gap is not None:
            parts.append(f"{distance}km / {gap}s")
        if speed is not None:
            parts.append(f"= {speed}km/h")
        alerts.append(Alert(
            plate_no=plate_no, reason=reason,
            severity=SEVERITY.get(reason, "warning"),
            from_camera=a.get("from", ""), to_camera=a.get("to", ""),
            gap_sec=gap, distance_km=distance, speed_kmh=speed,
            detected_at=detected_at, message=" ".join(parts),
        ))
    return alerts


def filter_alerts(alerts, min_severity="warning"):
    """按最低严重级别过滤：critical 只保留 critical，warning 全部保留。"""
    if min_severity == "critical":
        return [a for a in alerts if a.severity == "critical"]
    return list(alerts)


class Notifier(ABC):
    """通知通道接口（对照 Java `NotificationService`）。"""

    name = "notifier"

    @abstractmethod
    def send(self, alerts, subject="车牌轨迹异常告警"):
        """发送告警，返回成功送达的条数。"""


class LogNotifier(Notifier):
    """默认通道：写 Python 日志，不产生任何外部请求。"""

    name = "log"

    def send(self, alerts, subject="车牌轨迹异常告警"):
        for a in alerts:
            LOGGER.warning("[%s] %s", a.severity, a.message)
        return len(alerts)


class DryRunNotifier(Notifier):
    """预演通道：只收集待发送的 JSON 载荷，不实际发网络请求。"""

    name = "dry-run"

    def __init__(self):
        self.payloads = []

    def payload(self, alerts, subject="车牌轨迹异常告警"):
        return {
            "subject": subject,
            "count": len(alerts),
            "alerts": [a.to_dict() for a in alerts],
        }

    def send(self, alerts, subject="车牌轨迹异常告警"):
        self.payloads.append(self.payload(alerts, subject))
        return len(alerts)


class WebhookNotifier(Notifier):
    """POST JSON 到 Webhook；token 通过环境变量注入，不硬编码。"""

    name = "webhook"

    def __init__(self, url, token="", timeout=5.0):
        self.url = url
        self.token = token
        self.timeout = timeout

    def send(self, alerts, subject="车牌轨迹异常告警"):
        payload = json.dumps({
            "subject": subject, "count": len(alerts),
            "alerts": [a.to_dict() for a in alerts],
        }, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.url, data=payload,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if not (200 <= resp.status < 300):
                    raise RuntimeError(f"Webhook 返回 HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Webhook 返回 HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Webhook 发送失败: {self.url} ({exc})") from exc
        return len(alerts)


class EmailNotifier(Notifier):
    """SMTP 邮件通知（可选 STARTTLS）；用户名/密码由调用方从环境变量传入。"""

    name = "email"

    def __init__(self, host, port=587, user="", password="", sender="",
                 recipients=None, use_tls=True, timeout=10.0, smtp_factory=None):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.sender = sender or user
        self.recipients = list(recipients or [])
        self.use_tls = use_tls
        self.timeout = timeout
        self._smtp_factory = smtp_factory or smtplib.SMTP

    def send(self, alerts, subject="车牌轨迹异常告警"):
        msg = EmailMessage()
        msg["Subject"] = f"{subject} ({len(alerts)} 条)"
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)
        msg.set_content("\n".join(a.message for a in alerts), charset="utf-8")
        with self._smtp_factory(self.host, self.port, timeout=self.timeout) as smtp:
            if self.use_tls:
                smtp.starttls()
            if self.user and self.password:
                smtp.login(self.user, self.password)
            smtp.send_message(msg)
        return len(alerts)


def build_notifiers(options=None, dry_run=False):
    """根据参数 / 环境变量构造通道列表；无外部配置时降级为 LogNotifier。

    `options` 可为 argparse.Namespace 或 dict，字段：webhook、webhook_token、
    email、smtp_host、smtp_port、smtp_user、smtp_password、email_from、smtp_no_tls。
    """
    if dry_run:
        return [DryRunNotifier()]
    opt = options or {}

    def get(name, default=None):
        return opt.get(name, default) if isinstance(opt, dict) else getattr(opt, name, default)

    channels = []
    webhook = get("webhook") or os.environ.get("ALERT_WEBHOOK_URL")
    if webhook:
        token = get("webhook_token") or os.environ.get("ALERT_WEBHOOK_TOKEN", "")
        channels.append(WebhookNotifier(webhook, token=token))

    email_to = get("email") or os.environ.get("ALERT_EMAIL_TO")
    smtp_host = get("smtp_host") or os.environ.get("ALERT_SMTP_HOST")
    if email_to:
        if not smtp_host:
            raise ValueError("邮件通知需配置 --smtp-host 或 ALERT_SMTP_HOST")
        channels.append(EmailNotifier(
            host=smtp_host,
            port=get("smtp_port") or int(os.environ.get("ALERT_SMTP_PORT", "587")),
            user=get("smtp_user") or os.environ.get("ALERT_SMTP_USER", ""),
            password=get("smtp_password") or os.environ.get("ALERT_SMTP_PASSWORD", ""),
            sender=get("email_from") or os.environ.get("ALERT_EMAIL_FROM", ""),
            recipients=[x.strip() for x in email_to.split(",") if x.strip()],
            use_tls=not bool(get("smtp_no_tls")),
        ))
    return channels or [LogNotifier()]


def dispatch_alerts(alerts, notifiers, subject="车牌轨迹异常告警", dry_run=False):
    """依次分发到各通道，返回通道送达统计。"""
    result = {"total": len(alerts), "channels": []}
    for notifier in notifiers:
        if dry_run and not isinstance(notifier, DryRunNotifier):
            continue
        sent = notifier.send(alerts, subject=subject)
        result["channels"].append({"name": notifier.name, "sent": sent})
    return result
