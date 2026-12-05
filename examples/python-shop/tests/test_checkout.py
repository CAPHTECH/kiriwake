import pytest

from shop.checkout import Item, Order, checkout, coupon_discount


def test_basic_order_total():
    order = Order(items=[Item("A", price=1000, qty=2)])
    result = checkout(order)
    assert result["subtotal"] == 2000
    assert result["discount"] == 0
    assert result["shipping"] == 600
    # 2000 + 10% tax + 600 shipping
    assert result["total"] == 2800


def test_free_shipping_at_5000_on_mainland():
    order = Order(items=[Item("A", price=5000)])
    result = checkout(order)
    assert result["shipping"] == 0
    assert result["total"] == 5500


def test_remote_region_never_free_shipping():
    order = Order(items=[Item("A", price=5000)], region="okinawa")
    result = checkout(order)
    assert result["shipping"] == 1400
    assert result["total"] == 5500 + 1400


def test_bulk_food_discount_applies_at_10_items():
    order = Order(items=[Item("F", price=100, qty=10, category="food")])
    result = checkout(order)
    assert result["discount"] == 100


def test_member_gold_discount():
    order = Order(items=[Item("A", price=2000)], member_rank="gold")
    result = checkout(order)
    assert result["discount"] == 100


def test_coupons():
    assert coupon_discount(2999, "WELCOME500") == 0
    assert coupon_discount(3000, "WELCOME500") == 500
    assert coupon_discount(1000, "PCT10") == 100
    # percentage coupons are capped at 20%
    assert coupon_discount(1000, "PCT50") == 200
    with pytest.raises(ValueError):
        coupon_discount(1000, "BOGUS")


def test_invalid_orders_raise():
    with pytest.raises(ValueError):
        checkout(Order(items=[]))
    with pytest.raises(ValueError):
        checkout(Order(items=[Item("A", price=1000, qty=0)]))


def test_gift_wrap_adds_fee_and_note():
    order = Order(items=[Item("A", price=1000)], gift_wrap=True)
    result = checkout(order)
    assert result["shipping"] == 600 + 300
    assert "gift" in order.notes


def test_points_cannot_exceed_total():
    order = Order(items=[Item("A", price=1000)], use_points=10000)
    result = checkout(order)
    assert result["points_used"] == 1700
    assert result["total"] == 0
