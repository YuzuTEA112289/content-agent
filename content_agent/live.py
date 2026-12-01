"""Adapters for converting live-platform payloads into agent snapshots."""

from dataclasses import dataclass
from datetime import datetime, timezone
from collections import deque
import base64
import hashlib
import hmac
from threading import RLock
import json
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .models import InputError, parse_snapshot


class LiveSourceError(ValueError):
    pass


class DouyinWebhookAuthError(LiveSourceError):
    pass


class DouyinWebhookPayloadError(LiveSourceError):
    pass


def validate_snapshot(data):
    try:
        parse_snapshot(data)
    except InputError as exc:
        raise LiveSourceError("快照字段校验失败：" + str(exc)) from exc
    return data


def safe_remote_url(value):
    location = urlsplit(value)
    if location.scheme not in ("http", "https") or not location.hostname:
        raise LiveSourceError("直播数据地址必须是合法的 HTTP(S) 地址")
    if location.query or location.fragment:
        raise LiveSourceError("直播数据地址不得包含查询参数或片段")
    if location.scheme != "https" and location.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise LiveSourceError("远程直播数据地址必须使用 HTTPS")
    return value.rstrip("/")


class HttpSnapshotAdapter:
    """Fetch a normalized live snapshot from an authorized platform bridge."""

    def __init__(self, url, api_key="", timeout=3):
        self.url = safe_remote_url(url)
        self.api_key = api_key
        self.timeout = timeout

    def fetch(self):
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(self.url, headers=headers, method="GET")
        try:
            with build_opener().open(request, timeout=self.timeout) as response:
                body = response.read(262_145)
        except Exception as exc:
            raise LiveSourceError("无法获取实时直播快照：" + str(exc)) from exc
        if len(body) > 262_144:
            raise LiveSourceError("实时直播快照不能超过 256 KiB")
        try:
            data = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LiveSourceError("实时直播快照不是有效的 UTF-8 JSON") from exc
        if not isinstance(data, dict):
            raise LiveSourceError("实时直播快照必须是 JSON 对象")
        return data


class DouyinCommentReceiver:
    """Verify official Douyin comment callbacks and expose a pull snapshot."""

    _SIGNED_HEADERS = ("x-msg-type", "x-nonce-str", "x-roomid", "x-timestamp")
    _MAX_PENDING = 200
    _MAX_SEEN = 2000

    def __init__(self, secret, room_id, snapshot_api_key):
        if not isinstance(secret, str) or not secret or not secret.isascii() or len(secret) >= 100:
            raise LiveSourceError("抖音回调签名密钥必须是 1 到 99 个 ASCII 字符")
        if not isinstance(room_id, str) or not room_id or len(room_id) > 64:
            raise LiveSourceError("抖音直播间 ID 必须是 1 到 64 个字符")
        if (
            not isinstance(snapshot_api_key, str)
            or not snapshot_api_key.isascii()
            or len(snapshot_api_key) < 16
        ):
            raise LiveSourceError("抖音快照 API 密钥必须是至少 16 个 ASCII 字符")
        self.secret = secret
        self.room_id = room_id
        self.snapshot_api_key = snapshot_api_key
        self._lock = RLock()
        self._pending = deque(maxlen=self._MAX_PENDING)
        self._seen = set()
        self._seen_order = deque()

    def authorize_snapshot(self, authorization):
        expected = "Bearer " + self.snapshot_api_key
        return isinstance(authorization, str) and hmac.compare_digest(authorization, expected)

    def receive(self, headers, body):
        values = {key.lower(): value.strip() for key, value in headers.items()}
        signed_values = {}
        for key in self._SIGNED_HEADERS:
            value = values.get(key)
            if not value:
                raise DouyinWebhookAuthError("抖音回调缺少签名请求头")
            signed_values[key] = value
        signature = values.get("x-signature", "")
        if not signature:
            raise DouyinWebhookAuthError("抖音回调缺少签名")
        if not signed_values["x-timestamp"].isdigit():
            raise DouyinWebhookAuthError("抖音回调时间戳格式无效")

        try:
            body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DouyinWebhookPayloadError("抖音回调请求体必须是 UTF-8") from exc

        canonical = "&".join(
            f"{key}={signed_values[key]}" for key in sorted(signed_values)
        ).encode("utf-8")
        expected = base64.b64encode(
            hashlib.md5(
                canonical + body + self.secret.encode("ascii"),
                usedforsecurity=False,
            ).digest()
        ).decode("ascii")
        if not hmac.compare_digest(signature, expected):
            raise DouyinWebhookAuthError("抖音回调签名校验失败")
        if signed_values["x-roomid"] != self.room_id:
            raise DouyinWebhookAuthError("抖音回调直播间 ID 与配置不匹配")
        if signed_values["x-msg-type"] != "live_comment":
            raise DouyinWebhookPayloadError("当前仅接收 live_comment 评论回调")

        try:
            events = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise DouyinWebhookPayloadError("抖音回调请求体必须是有效 JSON") from exc
        if not isinstance(events, list):
            raise DouyinWebhookPayloadError("抖音评论回调必须是 JSON 数组")

        comments = []
        for event in events:
            if not isinstance(event, dict):
                raise DouyinWebhookPayloadError("抖音评论事件必须是 JSON 对象")
            msg_id = event.get("msg_id")
            content = event.get("content")
            if not isinstance(msg_id, str) or not msg_id or len(msg_id) > 128:
                raise DouyinWebhookPayloadError("抖音评论事件缺少有效 msg_id")
            if not isinstance(content, str) or len(content) > 200:
                raise DouyinWebhookPayloadError("抖音评论内容必须是不超过 200 字符的字符串")
            comments.append((msg_id, content.strip()))

        accepted = 0
        with self._lock:
            for msg_id, content in comments:
                if msg_id in self._seen:
                    continue
                self._seen.add(msg_id)
                self._seen_order.append(msg_id)
                if len(self._seen_order) > self._MAX_SEEN:
                    self._seen.discard(self._seen_order.popleft())
                if content:
                    self._pending.append(content)
                    accepted += 1
        return accepted

    def take_snapshot(self):
        with self._lock:
            comments = list(self._pending)
            self._pending.clear()
        return {
            "直播状态": {
                "当前阶段": "互动答疑",
                "已讲解时长": 0,
                "计划讲解时长": 300,
            },
            "弹幕数据": {"最近弹幕": comments},
        }


class LiveCapture:
    """Keep per-session live source configuration and latest decisions."""

    def __init__(self):
        self._lock = RLock()
        self._sources = {}
        self._initial = {}
        self._latest = {}
        self._status = {}

    def connect(self, session_id, data):
        if not isinstance(data, dict):
            raise LiveSourceError("直播采集配置必须是 JSON 对象")
        url = data.get("地址")
        if not isinstance(url, str):
            raise LiveSourceError("直播采集配置缺少地址")
        timeout = data.get("超时秒数", 3)
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise LiveSourceError("超时秒数必须大于 0 且不超过 30")
        api_key = data.get("API密钥", "")
        if not isinstance(api_key, str) or len(api_key) > 4096:
            raise LiveSourceError("API密钥必须是长度不超过 4096 的字符串")
        source = HttpSnapshotAdapter(url, api_key, timeout)
        initial_snapshot = validate_snapshot(source.fetch())
        checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._sources[session_id] = source
            self._initial[session_id] = initial_snapshot
            self._status[session_id] = {
                "快照校验": "通过",
                "最近成功时间": checked_at,
                "最近错误": "",
            }
        return {
            "会话ID": session_id,
            "采集状态": "已连接",
            "采集地址": source.url,
            "快照校验": "通过",
            "最近成功时间": checked_at,
        }

    def disconnect(self, session_id):
        with self._lock:
            removed = self._sources.pop(session_id, None) is not None
            self._initial.pop(session_id, None)
        return {"会话ID": session_id, "采集状态": "未连接" if not removed else "已断开"}

    def capture(self, session_id):
        with self._lock:
            source = self._sources.get(session_id)
            snapshot = self._initial.pop(session_id, None)
        if source is None:
            raise LiveSourceError("该会话尚未连接直播采集源")
        try:
            if snapshot is None:
                snapshot = validate_snapshot(source.fetch())
        except LiveSourceError as exc:
            with self._lock:
                self._status[session_id] = {
                    "快照校验": "失败",
                    "最近成功时间": self._status.get(session_id, {}).get("最近成功时间", ""),
                    "最近错误": str(exc),
                }
            raise
        snapshot["会话ID"] = session_id
        captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._latest[session_id] = snapshot
            self._status[session_id] = {
                "快照校验": "通过",
                "最近成功时间": captured_at,
                "最近错误": "",
            }
        return snapshot

    def latest(self, session_id):
        with self._lock:
            return self._latest.get(session_id)

    def status(self, session_id):
        with self._lock:
            return {
                "会话ID": session_id,
                "采集状态": "已连接" if session_id in self._sources else "未连接",
                "已接收快照": session_id in self._latest,
                **self._status.get(session_id, {
                    "快照校验": "未检查",
                    "最近成功时间": "",
                    "最近错误": "",
                }),
            }
