"""Validate the live snapshot and convert it to typed inputs."""

from dataclasses import dataclass
from decimal import Decimal
import re


class InputError(ValueError):
    """An invalid request that the caller can correct."""


STAGES = ("开场预热", "产品讲解", "促单环节", "互动答疑", "收尾")
STAGE_ALIASES = {
    "开场": "开场预热", "产品介绍": "产品讲解", "商品讲解": "产品讲解",
    "促单": "促单环节", "收口": "收尾", "答疑": "互动答疑",
}


def section(data, *names):
    for name in names:
        if name in data:
            value = data[name]
            if not isinstance(value, dict):
                raise InputError(f"{name}必须是 JSON 对象")
            return value
    return {}


def string(value, name, limit=200):
    if not isinstance(value, str) or len(value) > limit:
        raise InputError(f"{name}必须是长度不超过 {limit} 的字符串")
    return value.strip()


def whole_number(value, name, limit=100_000_000):
    if type(value) is not int or not 0 <= value <= limit:
        raise InputError(f"{name}必须是 0 到 {limit} 的整数")
    return value


def strings(value, name, count=200, limit=200):
    if not isinstance(value, list) or len(value) > count:
        raise InputError(f"{name}必须是最多 {count} 条的字符串数组")
    return tuple(filter(None, (string(item, name, limit) for item in value)))


@dataclass(frozen=True)
class LiveState:
    stage: str
    elapsed: int
    planned: int


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    size: str
    price: Decimal | None
    ingredients: tuple[str, ...]
    benefits: tuple[str, ...]
    attributes: dict[str, str]


@dataclass(frozen=True)
class Metrics:
    viewers: int | None
    conversion: Decimal | None
    stock: int | None
    trend: str


@dataclass(frozen=True)
class Snapshot:
    live: LiveState
    comments: tuple[str, ...]
    keyword_counts: dict[str, int]
    flagged_comments: tuple[str, ...]
    product: Product
    metrics: Metrics
    draft: str


def decimal_value(value, name, maximum, *, percent=False):
    if value is None:
        return None
    if type(value) not in (str, int, float):
        raise InputError(f"{name}必须是数字或数字字符串")
    raw = str(value).strip()
    if isinstance(value, str):
        pattern = r"[0-9]{1,9}(?:\.[0-9]{1,6})?" + (r"%?" if percent else "")
        if not re.fullmatch(pattern, raw):
            raise InputError(f"{name}的格式有误，小数最多 6 位")
    number = Decimal(raw.rstrip("%"))
    if not number.is_finite() or not 0 <= number <= maximum:
        raise InputError(f"{name}必须在 0 到 {maximum} 之间")
    number = number.normalize()
    if number.as_tuple().exponent < -6:
        raise InputError(f"{name}的小数最多 6 位")
    return number if number else Decimal(0)


def parse_snapshot(data):
    if not isinstance(data, dict):
        raise InputError("输入必须是 JSON 对象")
    live = section(data, "直播状态", "直播阶段")
    raw_stage = string(live.get("当前阶段", "产品讲解"), "当前阶段")
    stage = STAGE_ALIASES.get(raw_stage, raw_stage)
    if stage not in STAGES:
        raise InputError("当前阶段必须是：" + "、".join(STAGES))
    elapsed = whole_number(live.get("已讲解时长", live.get("已进行时长", 0)), "已讲解时长")
    planned = whole_number(live.get("计划讲解时长", live.get("计划阶段时长", 300)), "计划讲解时长")
    if not planned:
        raise InputError("计划讲解时长必须大于 0")

    chat = section(data, "弹幕数据")
    comments = strings(chat.get("最近30条弹幕", chat.get("最近弹幕", [])), "最近30条弹幕")
    summary = section(chat, "弹幕分析")
    raw_keywords = section(summary, "高频词", "关键词")
    if len(raw_keywords) > 60:
        raise InputError("高频词最多 60 项")
    keyword_counts = {}
    for key, value in raw_keywords.items():
        key = string(key, "高频词", 40)
        if key:
            count = whole_number(value, "高频词次数", 100_000)
            keyword_counts[key] = max(count, keyword_counts.get(key, 0))
    flags = strings(summary.get("负面言论", summary.get("负面反馈", [])), "负面言论")

    product = section(data, "商品数据", "产品数据")
    raw_sku = product.get("sku_id", product.get("SKU", ""))
    if type(raw_sku) is int and 0 <= raw_sku <= 10**20:
        raw_sku = str(raw_sku)
    sku = string(raw_sku, "sku_id", 60)
    label = string(live.get("当前产品", ""), "当前产品")
    if sku and ":" in label:
        label = label.split(":", 1)[0].strip()
    name = string(product.get("产品名称", product.get("商品名称", label)), "产品名称")
    raw_attributes = section(product, "已核实信息")
    if len(raw_attributes) > 30:
        raise InputError("已核实信息最多 30 项")
    attributes = {}
    for key, value in raw_attributes.items():
        label = string(key, "已核实信息键", 40)
        value = string(value, "已核实信息值")
        if label and value:
            attributes[label] = value

    metrics = section(data, "后台数据")
    viewers = metrics.get("在线人数", metrics.get("当前在线人数"))
    stock = metrics.get("库存")
    return Snapshot(
        LiveState(stage, elapsed, planned), comments, keyword_counts, flags,
        Product(
            sku, name,
            string(product.get("规格", ""), "规格", 80),
            decimal_value(product.get("价格"), "价格", 100_000_000),
            strings(product.get("成分", []), "成分", 30, 60),
            strings(product.get("功效", product.get("卖点", [])), "功效", 30, 60),
            attributes,
        ),
        Metrics(
            None if viewers is None else whole_number(viewers, "在线人数"),
            decimal_value(metrics.get("转化率"), "转化率", 100, percent=True),
            None if stock is None else whole_number(stock, "库存"),
            string(metrics.get("实时评论趋势", metrics.get("互动趋势", "")), "实时评论趋势", 40),
        ),
        string(data.get("待审核话术", ""), "待审核话术", 2000),
    )
