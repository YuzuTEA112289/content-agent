"""In-memory live-session aggregation and reports."""

from collections import Counter
from datetime import datetime, timezone
from threading import RLock
import re


SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class SessionStore:
    def __init__(self, limit=500):
        self.limit = limit
        self._lock = RLock()
        self._sessions = {}

    def validate_id(self, value):
        if not isinstance(value, str) or not SESSION_ID.fullmatch(value):
            raise ValueError("会话ID只能包含字母、数字、下划线或横线，长度不超过 64")
        return value

    def record(self, session_id, snapshot, result):
        session_id = self.validate_id(session_id)
        detail = result.get("决策详情", {})
        command = result.get("实时指令", {})
        with self._lock:
            session = self._sessions.setdefault(session_id, {"timeline": [], "topics": Counter()})
            topics = session["topics"]
            for topic in detail.get("话题", []):
                label = topic.get("主题")
                if label:
                    topics[label] += topic.get("频次", 0)
            session["timeline"].append({
                "时间": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "阶段": detail.get("当前阶段", ""),
                "优先级": command.get("优先级", ""),
                "建议话术": command.get("建议话术", ""),
                "动作建议": command.get("动作建议", ""),
                "触发依据": command.get("触发依据", ""),
                "合规状态": command.get("合规检查", ""),
            })
            if len(session["timeline"]) > self.limit:
                del session["timeline"][:-self.limit]
            session["last_result"] = result
            session["snapshot"] = snapshot
            return self.summary(session_id)

    def summary(self, session_id):
        session_id = self.validate_id(session_id)
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(session_id)
            timeline = session["timeline"]
            repeated = [
                {"主题": label, "累计频次": count}
                for label, count in session["topics"].most_common(8)
            ]
            compliance_count = sum(
                1 for item in timeline
                if item["合规状态"] in ("已替换", "待审核话术已拦截")
            )
            latest = timeline[-1] if timeline else {}
            return {
                "会话ID": session_id,
                "决策轮次": len(timeline),
                "重复话题": repeated,
                "合规拦截轮次": compliance_count,
                "最近阶段": latest.get("阶段", ""),
                "最近优先级": latest.get("优先级", ""),
                "最近触发依据": latest.get("触发依据", ""),
            }

    def timeline(self, session_id, limit=50):
        session_id = self.validate_id(session_id)
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(session_id)
            return list(session["timeline"][-max(1, min(limit, 500)):])

    def report(self, session_id):
        summary = self.summary(session_id)
        timeline = self.timeline(session_id)
        summary["决策轨迹"] = timeline
        return summary

    def active_count(self):
        with self._lock:
            return len(self._sessions)
