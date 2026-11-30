"""Orchestrate modules and return the host instruction and decision trace."""

from .compliance import Compliance
from .interaction import analyze
from .llm import ChatCompletions
from .models import parse_snapshot
from .sales import OPENERS, match
from .strategy import NEXT, Strategy


class ContentAgent:
    def __init__(self, strategy=None, compliance=None, model=None):
        self.strategy = strategy if strategy is not None else Strategy()
        self.compliance = compliance if compliance is not None else Compliance()
        self.model = model

    @classmethod
    def configured(cls, strategy_path=None):
        return cls(strategy=Strategy(strategy_path) if strategy_path else None,
                   model=ChatCompletions.from_env())

    def decide(self, data):
        snapshot = parse_snapshot(data)
        signals = analyze(snapshot.comments, snapshot.keyword_counts, snapshot.flagged_comments)
        draft = self.compliance.review(snapshot.draft)
        ranked = self.strategy.rank(self.strategy.candidates(snapshot, signals, draft))
        winner = ranked[0]
        text, action = winner.text, winner.action
        generator = "规则"
        prechecks = ()
        if winner.topic:
            talking_points = match(snapshot.product, snapshot.metrics, winner.topic)
            reviews = [self.compliance.review(point) for point in talking_points.points]
            prechecks = tuple(rule for item in reviews for rule in item.findings)
            points = tuple(dict.fromkeys(item.text for item in reviews))
            opener = "" if winner.key == "urgent" else OPENERS[0]
            text = opener + "".join(points)
            action = talking_points.action
            if self.model is not None and winner.key != "urgent":
                generated = self.model.draft(snapshot.live.stage, winner.topic.question, points)
                if generated:
                    generator = "大模型"
                    text = generated
                else:
                    generator = "规则回退"

        approved_text = self.compliance.review(text)
        approved_action = self.compliance.review(action)
        findings = {rule.code: rule for rule in (
            *draft.findings, *prechecks, *approved_text.findings, *approved_action.findings
        )}
        transition = next((item for item in ranked if item.key == "transition"), None)
        if transition is not None and winner is not transition:
            resolution = f"{winner.source}（{winner.score}）优先，暂缓{transition.source}（{transition.score}）。"
        elif transition is not None and len(ranked) > 1:
            resolution = f"执行阶段切换（{winner.score}），其他候选留待后续处理。"
        else:
            resolution = ""
        status = "通过"
        if findings:
            status = "已替换" if winner.key == "compliance" or prechecks or approved_text.findings or approved_action.findings else "待审核话术已拦截"
        return {
            "实时指令": {
                "优先级": self.strategy.priority(winner.score), "建议话术": approved_text.text,
                "动作建议": approved_action.text, "触发依据": winner.reason, "合规检查": status,
            },
            "决策详情": {
                "当前阶段": snapshot.live.stage, "建议阶段": (
                    NEXT[snapshot.live.stage] if winner.key == "transition" else snapshot.live.stage
                ),
                "剩余秒数": max(0, snapshot.live.planned - snapshot.live.elapsed),
                "生成方式": generator,
                "冲突处理": resolution,
                "话题": [
                    {"主题": signal.label, "频次": signal.count, "提问": signal.question_count,
                     "负面": signal.negative, "购买意向": signal.purchase_count, "语义分": signal.score}
                    for signal in signals[:8]
                ],
                "候选": [
                    {"来源": item.source, "主题": item.topic.label if item.topic else "",
                     "得分": item.score, "依据": item.reason, "已选": item is winner}
                    for item in ranked[:8]
                ],
                "合规命中": [
                    {"编号": rule.code, "类别": rule.category, "替代话术": rule.replacement}
                    for rule in findings.values()
                ],
            },
        }
