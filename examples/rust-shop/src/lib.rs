//! Order checkout for a small online shop (sample subject for kiriwake).

const TAX_RATE: f64 = 0.10;
const REMOTE_REGIONS: [&str; 2] = ["okinawa", "hokkaido"];

#[derive(Clone, Debug)]
pub struct Item {
    pub sku: String,
    pub price: i64,
    pub qty: i64,
    pub weight_g: i64,
    pub category: String,
}

impl Item {
    pub fn new(sku: &str, price: i64) -> Item {
        Item { sku: sku.to_string(), price, qty: 1, weight_g: 500, category: "general".to_string() }
    }
}

#[derive(Clone, Debug, Default)]
pub struct Order {
    pub items: Vec<Item>,
    pub region: String,
    pub member_rank: String,
    pub coupon: String,
    pub gift_wrap: bool,
    pub use_points: i64,
    pub express: bool,
    pub notes: Vec<String>,
}

#[derive(Debug, PartialEq)]
pub struct Receipt {
    pub subtotal: i64,
    pub discount: i64,
    pub shipping: i64,
    pub points_used: i64,
    pub total: i64,
}

pub fn subtotal(order: &Order) -> Result<i64, String> {
    let mut total = 0;
    for item in &order.items {
        if item.qty <= 0 {
            return Err(format!("bad qty for {}", item.sku));
        }
        total += item.price * item.qty;
    }
    Ok(total)
}

pub fn bulk_discount(order: &Order) -> i64 {
    let food_qty: i64 = order.items.iter().filter(|i| i.category == "food").map(|i| i.qty).sum();
    if food_qty >= 10 {
        let food_total: i64 =
            order.items.iter().filter(|i| i.category == "food").map(|i| i.price * i.qty).sum();
        return food_total / 10;
    }
    0
}

pub fn member_discount(amount: i64, rank: &str) -> i64 {
    match rank {
        "gold" => amount * 5 / 100,
        "silver" => amount * 3 / 100,
        _ => 0,
    }
}

pub fn coupon_discount(amount: i64, code: &str) -> Result<i64, String> {
    if code.is_empty() {
        return Ok(0);
    }
    if code == "WELCOME500" {
        if amount < 3000 {
            return Ok(0);
        }
        return Ok(500);
    }
    if let Some(rest) = code.strip_prefix("PCT") {
        let mut pct: i64 = rest.parse().map_err(|_| format!("bad coupon {code}"))?;
        if pct > 20 {
            pct = 20;
        }
        return Ok(amount * pct / 100);
    }
    Err(format!("unknown coupon {code}"))
}

pub fn shipping_fee(order: &Order, amount: i64) -> i64 {
    let weight: i64 = order.items.iter().map(|i| i.weight_g * i.qty).sum();
    let remote = REMOTE_REGIONS.contains(&order.region.as_str());
    let mut fee = if amount >= 5000 && !remote {
        0
    } else {
        let mut f = 600;
        if weight > 5000 {
            f += 400;
        }
        if remote {
            f += 800;
        }
        f
    };
    if order.express {
        fee += 500;
    }
    fee
}

pub fn apply_points(amount: i64, points: i64) -> (i64, i64) {
    if points <= 0 {
        return (amount, 0);
    }
    let used = points.min(amount);
    (amount - used, used)
}

pub fn checkout(order: &mut Order) -> Result<Receipt, String> {
    if order.items.is_empty() {
        return Err("empty order".to_string());
    }
    let base = subtotal(order)?;
    let mut discount = bulk_discount(order);
    discount += member_discount(base - discount, &order.member_rank);
    discount += coupon_discount(base - discount, &order.coupon)?;
    let goods = base - discount;
    let mut fee = shipping_fee(order, goods);
    if order.gift_wrap {
        fee += 300;
        order.notes.push("gift".to_string());
    }
    let taxed = (goods as f64 + goods as f64 * TAX_RATE + 0.5) as i64;
    let (total, used) = apply_points(taxed + fee, order.use_points);
    Ok(Receipt { subtotal: base, discount, shipping: fee, points_used: used, total })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn member_ranks() {
        assert_eq!(member_discount(1000, "gold"), 50);
        assert_eq!(member_discount(1000, "none"), 0);
    }
}
