"""Adapters for converting live-platform payloads into agent snapshots."""

from dataclasses import dataclass
from threading import RLock
import json
from urllib.parse import urlsplit
from urllib.request import Request, build_opener


class LiveSourceError(ValueError):
    pass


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


class LiveCapture:
    """Keep per-session live source configuration and latest decisions."""

    def __init__(self):
        self._lock = RLock()
        self._sources = {}
        self._latest = {}

    def connect(self, session_id, data):
        if not isinstance(data, dict):
            raise LiveSourceError("直播采集配置必须是 JSON 对象")
        url = data.get("地址")
        if not isinstance(url, str):
            raise LiveSourceError("直播采集配置缺少地址")
        timeout = data.get("超时秒数", 3)
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise LiveSourceError("超时秒数必须大于 0 且不超过 30")
        source = HttpSnapshotAdapter(url, data.get("API密钥", ""), timeout)
        with self._lock:
            self._sources[session_id] = source
        return {"会话ID": session_id, "采集状态": "已连接", "采集地址": source.url}

    def disconnect(self, session_id):
        with self._lock:
            removed = self._sources.pop(session_id, None) is not None
        return {"会话ID": session_id, "采集状态": "未连接" if not removed else "已断开"}

    def capture(self, session_id):
        with self._lock:
            source = self._sources.get(session_id)
        if source is None:
            raise LiveSourceError("该会话尚未连接直播采集源")
        snapshot = source.fetch()
        snapshot["会话ID"] = session_id
        with self._lock:
            self._latest[session_id] = snapshot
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
            }
