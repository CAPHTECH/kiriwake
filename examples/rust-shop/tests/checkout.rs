use shop::*;

fn order(items: Vec<Item>) -> Order {
    Order { items, region: "honshu".into(), member_rank: "none".into(), ..Default::default() }
}

#[test]
fn basic_order_total() {
    let mut o = order(vec![Item { qty: 2, ..Item::new("A", 1000) }]);
    let r = checkout(&mut o).unwrap();
    assert_eq!(r.subtotal, 2000);
    assert_eq!(r.shipping, 600);
    assert_eq!(r.total, 2800);
}

#[test]
fn free_shipping_at_5000_on_mainland() {
    let mut o = order(vec![Item::new("A", 5000)]);
    let r = checkout(&mut o).unwrap();
    assert_eq!(r.shipping, 0);
    assert_eq!(r.total, 5500);
}

#[test]
fn remote_region_never_free_shipping() {
    let mut o = order(vec![Item::new("A", 5000)]);
    o.region = "okinawa".into();
    let r = checkout(&mut o).unwrap();
    assert_eq!(r.shipping, 1400);
}

#[test]
fn coupons() {
    assert_eq!(coupon_discount(2999, "WELCOME500"), Ok(0));
    assert_eq!(coupon_discount(3000, "WELCOME500"), Ok(500));
    assert_eq!(coupon_discount(1000, "PCT10"), Ok(100));
    assert_eq!(coupon_discount(1000, "PCT50"), Ok(200));
    assert!(coupon_discount(1000, "BOGUS").is_err());
}

#[test]
fn invalid_orders_raise() {
    assert!(checkout(&mut order(vec![])).is_err());
    assert!(checkout(&mut order(vec![Item { qty: 0, ..Item::new("A", 1000) }])).is_err());
}

#[test]
fn gift_wrap_adds_fee_and_note() {
    let mut o = order(vec![Item::new("A", 1000)]);
    o.gift_wrap = true;
    let r = checkout(&mut o).unwrap();
    assert_eq!(r.shipping, 900);
    assert_eq!(o.notes, vec!["gift".to_string()]);
}

#[test]
fn points_cannot_exceed_total() {
    let mut o = order(vec![Item::new("A", 1000)]);
    o.use_points = 10000;
    let r = checkout(&mut o).unwrap();
    assert_eq!(r.points_used, 1700);
    assert_eq!(r.total, 0);
}
