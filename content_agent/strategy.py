"""Time-aware rundown and configurable priority arbitration."""

from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path

from .interaction import Signal
from .models import STAGES
from .sales import format_number


DEFAULT_PATH = Path(__file__).with_name("strategy.json")
NEXT = dict(zip(STAGES, STAGES[1:] + (None,)))
ROUTINES = {
    "开场预热": ("欢迎进来的朋友，想了解哪款产品，可以在评论区留言。",
                 "留意评论区，把关注最多的问题带到商品讲解。"),
    "产品讲解": ("我们先看这款的规格，再给大家展示包装上的使用说明。",
                 "把产品标签与规格对准镜头。"),
    "促单环节": ("有需要的朋友可以点开商品卡确认规格和实付金额。",
                 "打开对应商品卡，请观众确认商品和结算信息。"),
    "互动答疑": ("大家还有规格、用法或售后的问题，可以发到评论区。",
                 "留出一轮答疑时间。"),
    "收尾": ("感谢今天来看直播的朋友，订单及售后信息可以在订单页查看。",
             "检查待回复的售后问题，按流程结束直播。"),
}
TRANSITIONS = {
    "产品讲解": ("接下来我们看这款的规格和使用说明。", "将商品和外包装拿到镜头前。"),
    "促单环节": ROUTINES["促单环节"],
    "互动答疑": ROUTINES["互动答疑"],
    "收尾": ROUTINES["收尾"],
}


@dataclass(frozen=True)
class Candidate:
    key: str
    source: str
    score: int
    reason: str
    text: str = ""
    action: str = ""
    topic: Signal | None = None


class Strategy:
    def __init__(self, path=DEFAULT_PATH):
        defaults = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        updates = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path) != DEFAULT_PATH else {}
        if not isinstance(updates, dict) or updates.keys() - defaults.keys():
            raise ValueError("策略配置必须是 JSON 对象，字段参照内置 strategy.json")
        self.settings = defaults | updates
        for key, value in self.settings.items():
            if key == "紧急信号":
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    raise ValueError("紧急信号必须是字符串数组")
            elif key == "低转化阈值百分数":
                if type(value) not in (int, float) or not 0 <= value <= 100:
                    raise ValueError("低转化阈值百分数须在 0–100 内")
            elif type(value) is not int or not 0 <= value <= 100_000:
                raise ValueError(f"{key}必须是非负整数")
        if self.settings["中优先级分数"] > self.settings["高优先级分数"]:
            raise ValueError("中优先级分数必须小于或等于高优先级分数")
        if self.settings["紧急聚合阈值"] < 1:
            raise ValueError("紧急聚合阈值必须大于 0")

    def candidates(self, snapshot, signals, reviewed_draft):
        s = self.settings
        live, metrics = snapshot.live, snapshot.metrics
        next_stage = NEXT[live.stage]
        remaining = live.planned - live.elapsed
        sold_out = metrics.stock == 0
        sold_out_text = "这款当前显示缺货，后续库存以商品卡更新为准。"
        sold_out_action = "暂停推荐该商品的下单入口。"
        routine_text, routine_action = (sold_out_text, sold_out_action) if (
            sold_out and live.stage == "促单环节"
        ) else ROUTINES[live.stage]
        choices = [Candidate("routine", "阶段流程", 10, f"当前处于{live.stage}。", routine_text, routine_action)]
        if next_stage and not (sold_out and next_stage == "促单环节") and remaining <= s["阶段切换窗口"]:
            score = s["到点切换分数"] if remaining <= 0 else s["临近切换分数"]
            timing = "已达到计划时长" if remaining <= 0 else f"距计划切换还有{remaining}秒"
            text, action = TRANSITIONS[next_stage]
            choices.append(Candidate("transition", "阶段切换", score, f"{timing}，下一阶段是{next_stage}。", text, action))
        for signal in signals:
            if sold_out and signal.key == "purchase":
                continue
            urgent = signal.key in s["紧急信号"] and (signal.negative or signal.count >= s["紧急聚合阈值"])
            score = s["紧急分数"] if urgent else signal.score
            if signal.key == "purchase" and live.stage == "促单环节" and metrics.stock != 0:
                score += s["购买意向加分"]
            if signal.count >= s["高频阈值"] and not urgent:
                score += s["高频加分"]
                if metrics.trend in ("下降", "下滑"):
                    score += s["互动下降加分"]
            if score >= s["候选得分下限"]:
                reason = f"弹幕中「{signal.label}」出现 {signal.count} 次"
                if signal.negative:
                    reason += f"，其中 {signal.negative} 条为负面反馈"
                choices.append(Candidate("urgent" if urgent else "interaction", "弹幕互动", score,
                                         reason + "。", topic=signal))
        threshold = Decimal(str(s["低转化阈值百分数"]))
        if (live.stage == "促单环节" and metrics.stock != 0 and metrics.viewers is not None
                and metrics.viewers >= s["最低在线人数"] and metrics.conversion is not None
                and metrics.conversion < threshold):
            choices.append(Candidate(
                "conversion", "后台数据", s["低转化分数"],
                f"当前在线 {metrics.viewers} 人，转化率 {format_number(metrics.conversion)}%，低于配置阈值。",
                "感兴趣的朋友可以先查看商品的规格和最终结算金额。",
                "打开商品卡，演示核对规格与结算金额的步骤。",
            ))
        if sold_out:
            choices.append(Candidate("sold_out", "后台数据", 100, "后台库存为 0。",
                                     sold_out_text, sold_out_action))
        if reviewed_draft.findings:
            choices.append(Candidate("compliance", "合规审查", s["违规分数"], "待审核话术命中合规词库。",
                                     reviewed_draft.text, "暂停使用原话术，换成已复核的建议话术。"))
        return choices

    def rank(self, candidates):
        precedence = {"compliance": 7, "urgent": 6, "sold_out": 5, "interaction": 4,
                      "transition": 3, "conversion": 2, "routine": 1}
        return sorted(candidates, key=lambda item: (
            -item.score, -precedence[item.key], -(item.topic.count if item.topic else 0),
            item.topic.key if item.topic else "",
        ))

    def priority(self, score):
        if score >= self.settings["高优先级分数"]:
            return "高"
        return "中" if score >= self.settings["中优先级分数"] else "低"
