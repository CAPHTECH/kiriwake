# Writing metamorphic tests

A metamorphic test needs no hand-computed expected value. It runs the code on a *source*
input and on a *follow-up* input made by a transformation, then asserts a relation between
the two results. Use it when the right answer is unclear but how the answer should *change* is clear.

Guidelines:

- Name the test after the relation (`mr_` prefix or a `metamorphic` group), so a failure reads
  as "this relation broke".
- Try the relation on a few source inputs (a loop or a table), not just one.
- Keep each test to one relation. kiriwake treats a broken relation as an ordinary failing test,
  so one relation per test keeps the coverage matrix sharp.
- Pick the relation kiriwake proposed for the group (`relations` in `kiriwake suggest` /
  `kiriwake next`). One that `separates` some blocks of the group also splits it.

The examples use the shop examples in this repository (`examples/*-shop`):

- **permute**: reordering the cart does not change the total.
- **irrelevant**: adding a non-food item does not change the bulk food discount.
- **cap**: a 50% coupon gives the same discount as a 30% one (both are capped at 20%).

## Python (pytest)

```python
import pytest

from shop.checkout import Item, Order, bulk_discount, checkout, coupon_discount

CARTS = [
    [Item("A", 1200, qty=2), Item("B", 800, qty=10, category="food"), Item("C", 300)],
    [Item("A", 5000), Item("B", 100, qty=3)],
]


@pytest.mark.parametrize("items", CARTS)
def test_mr_cart_order_does_not_change_total(items):
    assert checkout(Order(items=list(items)))["total"] == checkout(Order(items=items[::-1]))["total"]


def test_mr_non_food_item_does_not_change_bulk_food_discount():
    food = [Item("F", 100, qty=10, category="food")]
    assert bulk_discount(Order(items=food + [Item("G", 5000)])) == bulk_discount(Order(items=food))


@pytest.mark.parametrize("amount", [1000, 4321])
def test_mr_percentage_coupon_is_capped(amount):
    assert coupon_discount(amount, "PCT50") == coupon_discount(amount, "PCT30")
```

## JavaScript / TypeScript (Jest)

```js
const { checkout, couponDiscount } = require("../src/checkout");

const carts = [
  [{ sku: "A", price: 1200, qty: 2 }, { sku: "B", price: 800, qty: 10, category: "food" }, { sku: "C", price: 300, qty: 1 }],
  [{ sku: "A", price: 5000, qty: 1 }, { sku: "B", price: 100, qty: 3 }],
];

test.each(carts)("MR: cart order does not change the total (%#)", (...items) => {
  const a = checkout({ items: [...items], region: "honshu" });
  const b = checkout({ items: [...items].reverse(), region: "honshu" });
  expect(b.total).toBe(a.total);
});

test("MR: a percentage coupon is capped", () => {
  for (const amount of [1000, 4321]) {
    expect(couponDiscount(amount, "PCT50")).toBe(couponDiscount(amount, "PCT30"));
  }
});
```

## Go

```go
func TestMRNonFoodItemKeepsBulkDiscount(t *testing.T) {
	food := []Item{{SKU: "F", Price: 100, Qty: 10, Category: "food"}}
	before := BulkDiscount(&Order{Items: food})
	after := BulkDiscount(&Order{Items: append(append([]Item{}, food...), Item{SKU: "G", Price: 5000, Qty: 1})})
	if before != after {
		t.Fatalf("adding a non-food item changed the bulk discount: %d -> %d", before, after)
	}
}

func TestMRPercentageCouponIsCapped(t *testing.T) {
	for _, amount := range []int{1000, 4321} {
		a, errA := CouponDiscount(amount, "PCT50")
		b, errB := CouponDiscount(amount, "PCT30")
		if errA != nil || errB != nil || a != b {
			t.Fatalf("amount %d: PCT50=%d PCT30=%d (%v %v)", amount, a, b, errA, errB)
		}
	}
}
```

## Rust (cargo test)

```rust
use shop::*;

fn order(items: Vec<Item>) -> Order {
    Order { items, region: "honshu".into(), member_rank: "none".into(), ..Default::default() }
}

#[test]
fn mr_cart_order_does_not_change_total() {
    let items = vec![
        Item { qty: 2, ..Item::new("A", 1200) },
        Item { qty: 10, category: "food".into(), ..Item::new("B", 800) },
        Item::new("C", 300),
    ];
    let mut reversed = items.clone();
    reversed.reverse();
    let a = checkout(&mut order(items)).unwrap();
    let b = checkout(&mut order(reversed)).unwrap();
    assert_eq!(a.total, b.total);
}

#[test]
fn mr_non_food_item_does_not_change_bulk_food_discount() {
    let food = vec![Item { qty: 10, category: "food".into(), ..Item::new("F", 100) }];
    let mut more = food.clone();
    more.push(Item::new("G", 5000));
    assert_eq!(bulk_discount(&order(food)), bulk_discount(&order(more)));
}

#[test]
fn mr_percentage_coupon_is_capped() {
    for amount in [1000, 4321] {
        assert_eq!(coupon_discount(amount, "PCT50"), coupon_discount(amount, "PCT30"));
    }
}
```

## Other relations kiriwake proposes

- **boundary**: run just below and just above a threshold (`amount >= 5000`): the results
  differ only by that branch's effect (free shipping), and values further from the threshold
  follow the same formula.
- **swap**: change a value tested for equality (`rank == "gold"`) to two other values: the
  two others give the same result.
- **flag**: toggle one flag (`gift_wrap`) on two different carts: the change it causes is the
  same for both (+300 yen here).
- **scale**: double an amount fed into a rate (`* TAX_RATE`): the tax term doubles, up to rounding.
