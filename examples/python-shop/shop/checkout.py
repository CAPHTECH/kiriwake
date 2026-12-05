"""Order checkout for a small online shop (sample subject for kiriwake)."""
from dataclasses import dataclass, field

TAX_RATE = 0.10
REMOTE_REGIONS = {"okinawa", "hokkaido"}


@dataclass
class Item:
    sku: str
    price: int          # yen, tax excluded
    qty: int = 1
    weight_g: int = 500
    category: str = "general"


@dataclass
class Order:
    items: list
    region: str = "honshu"
    member_rank: str = "none"      # none / silver / gold
    coupon: str = ""
    gift_wrap: bool = False
    use_points: int = 0
    express: bool = False
    notes: list = field(default_factory=list)


def subtotal(order):
    total = 0
    for item in order.items:
        if item.qty <= 0:
            raise ValueError(f"bad qty for {item.sku}")
        total += item.price * item.qty
    return total


def bulk_discount(order):
    """10% off food when 10 or more food items are bought."""
    food_qty = sum(i.qty for i in order.items if i.category == "food")
    if food_qty >= 10:
        food_total = sum(i.price * i.qty for i in order.items if i.category == "food")
        return food_total // 10
    return 0


def member_discount(amount, rank):
    if rank == "gold":
        return amount * 5 // 100
    elif rank == "silver":
        return amount * 3 // 100
    return 0


def coupon_discount(amount, code):
    if not code:
        return 0
    if code == "WELCOME500":
        if amount < 3000:
            return 0
        return 500
    if code.startswith("PCT"):
        pct = int(code[3:])
        if pct > 20:
            pct = 20
        return amount * pct // 100
    raise ValueError(f"unknown coupon {code}")


def shipping_fee(order, amount):
    weight = sum(i.weight_g * i.qty for i in order.items)
    if amount >= 5000 and order.region not in REMOTE_REGIONS:
        fee = 0
    else:
        fee = 600
        if weight > 5000:
            fee += 400
        if order.region in REMOTE_REGIONS:
            fee += 800
    if order.express:
        fee += 500
    return fee


def apply_points(amount, points):
    if points <= 0:
        return amount, 0
    used = min(points, amount)
    return amount - used, used


def checkout(order):
    if not order.items:
        raise ValueError("empty order")
    base = subtotal(order)
    discount = bulk_discount(order)
    discount += member_discount(base - discount, order.member_rank)
    discount += coupon_discount(base - discount, order.coupon)
    goods = base - discount
    fee = shipping_fee(order, goods)
    if order.gift_wrap:
        fee += 300
        order.notes.append("gift")
    taxed = goods + (goods * TAX_RATE)
    taxed = int(taxed + 0.5)
    total, used = apply_points(taxed + fee, order.use_points)
    return {
        "subtotal": base,
        "discount": discount,
        "shipping": fee,
        "points_used": used,
        "total": total,
    }
