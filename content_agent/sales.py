"""Turn structured product facts into topic-specific talking points."""

from dataclasses import dataclass


KEYS = {
    "skin": ("适用肤质", "肤质", "适用人群"),
    "sample": ("小样", "赠品"),
    "usage": ("使用方法", "用法"),
    "shipping": ("发货", "配送"),
    "refund": ("售后", "退换"),
    "ingredients": ("完整成分",),
}

FALLBACKS = {
    "skin": ("具体适用肤质请查看产品标签或咨询客服。", "展示产品标签，提醒观众核对适用信息。"),
    "sample": ("小样和赠品请以商品页当前活动说明为准。", "打开商品页，核对赠品栏。"),
    "usage": ("使用方式请以产品标签列明的说明为准。", "把使用说明对准镜头。"),
    "shipping": ("发货时间和配送范围请以订单页面显示为准。", "展示商品页的配送说明入口。"),
    "refund": ("退换条件请在商品页和订单售后入口查看。", "在页面中指向客服和售后入口。"),
    "price": ("优惠和实付金额请以结算页面显示为准。", "打开商品卡并提醒观众查看结算金额。"),
    "ingredients": ("成分请以产品包装上的成分表为准。", "将产品成分表对准镜头。"),
    "size": ("具体规格请以商品页所选款式为准。", "展示商品规格栏。"),
    "benefit": ("可以先看产品标签列明的用途，再结合护理需求选择。", "展示包装用途和使用说明。"),
    "stock": ("库存以商品卡实时显示为准。", "打开商品卡，确认所选规格的库存。"),
    "purchase": ("可以点开商品卡核对规格和实付金额，确认后下单。", "打开对应的商品卡。"),
    "reaction": ("如果使用时感到不适，请先停止使用，并联系售后反馈。",
                 "暂停促单，提示售后入口并邀请对方私下提供订单信息。"),
    "feedback": ("我先听一下具体反馈。有使用或订单问题，可以联系售后进一步说明。",
                 "邀请观众补充问题，提醒通过售后渠道反馈订单信息。"),
}

OPENERS = (
    "先回答大家最关心的问题。",
    "我给大家补充一下这款的信息。",
    "我们先看一下这款的具体信息。",
)


@dataclass(frozen=True)
class TalkingPoints:
    points: tuple[str, ...]
    action: str


def format_number(value):
    return format(value, "f")


def facts(product, metrics):
    points = {}
    if product.size:
        points["size"] = f"这款规格是{product.size}。"
    if product.price is not None:
        points["price"] = f"目前展示价为{format_number(product.price)}元，实付金额以结算页为准。"
    if product.ingredients:
        ingredients = "、".join(product.ingredients)
        points["ingredients"] = f"产品资料列出的成分包括{ingredients}，完整成分请查看包装。"
    if product.benefits:
        benefits = "、".join(product.benefits)
        points["benefit"] = f"根据产品资料，这款主要面向{benefits}等护理需求。"
    if metrics.stock is not None:
        points["stock"] = ("当前库存快照显示无货，后续以商品卡为准。" if metrics.stock == 0 else
                           f"当前库存快照显示{metrics.stock}件，实时库存以商品卡为准。")
    for topic, keys in KEYS.items():
        value = next((product.attributes[key] for key in keys if key in product.attributes), "")
        if value:
            points.setdefault(topic, value.rstrip("。！？!?") + "。")
    return points


def match(product, metrics, signal):
    verified = facts(product, metrics)
    key = signal.key
    primary, action = FALLBACKS.get(key, (
        "这个问题需要核对一下，请先参考商品页或向客服确认。",
        "在后台核实原问题，再在下一轮答疑中补充。",
    ))
    primary = verified.get(key, primary)
    if key == "skin" and key not in verified and "ingredients" in verified:
        return TalkingPoints((primary, verified["ingredients"]), "先展示适用信息，再把成分表对准镜头。")
    extra_keys = {
        "price": ("size",), "ingredients": ("size",), "benefit": ("ingredients", "size"),
        "purchase": ("stock", "price"), "skin": ("ingredients",),
    }.get(key, ())
    return TalkingPoints((primary,) + tuple(verified[t] for t in extra_keys if t in verified), action)
