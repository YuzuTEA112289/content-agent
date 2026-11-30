"""Extract intents and merge synonymous questions within one snapshot."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    question: str
    keywords: tuple[str, ...]
    weight: int


TOPICS = (
    Topic("reaction", "使用不适", "使用后出现了不适，该怎么处理？",
          ("过敏", "刺痛", "红肿", "起疹", "烂脸", "不舒服", "不适", "灼热", "发痒"), 35),
    Topic("skin", "肤质适配", "这款适合哪类肤质？",
          ("油皮", "干皮", "混油", "混干", "敏感肌", "肤质", "油性", "干性", "闷痘"), 20),
    Topic("sample", "小样与赠品", "这款有小样或赠品吗？",
          ("小样", "试用装", "赠品", "送什么", "有赠", "试用"), 12),
    Topic("price", "价格与优惠", "这款价格和优惠怎么查看？",
          ("多少钱", "太贵", "价格", "下单价", "到手", "优惠", "贵", "划算", "便宜", "券", "折扣", "秒杀"), 15),
    Topic("ingredients", "成分", "这款有哪些成分？",
          ("成分", "配方", "烟酰胺", "水杨酸", "酒精", "香精"), 12),
    Topic("usage", "使用方式", "这款怎么用？",
          ("怎么用", "如何使用", "使用方法", "怎么涂", "用量", "早晚"), 13),
    Topic("shipping", "发货", "发货时间和配送范围怎么查？",
          ("发货", "快递", "包邮", "配送", "多久到"), 12),
    Topic("refund", "退换与售后", "这款的售后规则在哪里看？",
          ("退货", "退换", "退款", "售后", "投诉", "运费险"), 21),
    Topic("size", "规格", "这款是什么规格？",
          ("规格", "多少毫升", "多大", "净含量", "容量"), 10),
    Topic("benefit", "产品卖点", "这款主要面向哪些日常护理需求？",
          ("功效", "效果", "保湿", "控油", "修护", "有用吗", "清爽"), 10),
    Topic("stock", "库存", "这款还有库存吗？",
          ("库存", "还有货", "有货吗", "补货", "卖完", "抢不到"), 15),
    Topic("purchase", "下单意向", "在哪里下单？",
          ("怎么买", "想买", "下单", "拍了", "上链接", "买了", "链接在哪", "冲了"), 15),
)
BY_KEY = {topic.key: topic for topic in TOPICS}
NEGATIVE = ("太贵", "失望", "踩雷", "骗人", "差评", "不好用", "投诉", "刺痛", "红肿", "过敏了", "烂脸")
QUESTION = ("吗", "么", "呢", "多少", "怎么", "如何", "哪里", "能不能", "可不可以", "有没有", "是否")
IGNORED_QUESTIONS = {"吗", "么", "呢", "真的吗", "是吗"}


def normalized(text):
    return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text).casefold())


@dataclass(frozen=True)
class Signal:
    key: str
    label: str
    question: str
    count: int
    negative: int
    question_count: int
    purchase_count: int
    score: int


def topic_keys(clean):
    return [topic.key for topic in TOPICS if any(word in clean for word in topic.keywords)]


def intents(raw, clean):
    found = []
    if "?" in unicodedata.normalize("NFKC", raw) or any(word in clean for word in QUESTION):
        found.append("提问")
    if any(word in clean for word in NEGATIVE):
        found.append("负面")
    if any(word in clean for word in BY_KEY["purchase"].keywords):
        found.append("购买意向")
    return found or ["普通互动"]


def analyze(comments, keyword_counts, flags):
    observed = defaultdict(Counter)
    flagged = Counter(normalized(item) for item in flags if normalized(item))
    unknown = {}
    for raw in comments:
        clean = normalized(raw)
        if not clean:
            continue
        labels = intents(raw, clean)
        if flagged[clean]:
            flagged[clean] -= 1
            if "负面" not in labels:
                labels.append("负面")
        keys = topic_keys(clean)
        if not keys and "提问" in labels and clean not in IGNORED_QUESTIONS:
            key = "other:" + clean
            unknown[key] = True
            keys = [key]
        elif not keys and "负面" in labels:
            keys = ["feedback"]
        for key in keys:
            observed[key]["count"] += 1
            observed[key].update(labels)

    for clean, repeats in flagged.items():
        if not repeats:
            continue
        for key in topic_keys(clean) or ["feedback"]:
            observed[key]["count"] += repeats
            observed[key]["负面"] += repeats

    summaries = Counter()
    for word, count in keyword_counts.items():
        for key in topic_keys(normalized(word)):
            summaries[key] = max(count, summaries[key])
    signals = []
    for key in sorted(set(observed) | set(summaries)):
        counts = observed[key]
        count = max(counts["count"], summaries[key])
        if count == 0 or (key in unknown and count < 2):
            continue
        topic = BY_KEY.get(key)
        fallback = ("其他负面反馈", "是否有具体的使用或服务反馈？") if key == "feedback" else (
            "其他重复问题", "有观众重复提出一个尚未归类的问题。",
        )
        label, question = (topic.label, topic.question) if topic else fallback
        weight = topic.weight if topic else 8
        negative = counts["负面"]
        question_count = counts["提问"]
        purchase_count = counts["购买意向"]
        score = min(100, 18 + weight + min(count, 6) * 7 + min(negative, 3) * 10
                    + min(question_count, 3) * 2 + min(purchase_count, 2) * 4)
        signals.append(Signal(key, label, question, count, negative, question_count, purchase_count, score))
    return sorted(signals, key=lambda item: (-item.score, -item.count, item.key))
