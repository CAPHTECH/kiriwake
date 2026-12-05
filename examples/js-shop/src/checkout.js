// Order checkout for a small online shop (sample subject for kiriwake).
const TAX_RATE = 0.1;
const REMOTE_REGIONS = new Set(["okinawa", "hokkaido"]);

function subtotal(order) {
  let total = 0;
  for (const item of order.items) {
    if (item.qty <= 0) {
      throw new Error(`bad qty for ${item.sku}`);
    }
    total += item.price * item.qty;
  }
  return total;
}

function bulkDiscount(order) {
  const food = order.items.filter((i) => i.category === "food");
  const foodQty = food.reduce((n, i) => n + i.qty, 0);
  if (foodQty >= 10) {
    const foodTotal = food.reduce((n, i) => n + i.price * i.qty, 0);
    return Math.floor(foodTotal / 10);
  }
  return 0;
}

function memberDiscount(amount, rank) {
  if (rank === "gold") {
    return Math.floor((amount * 5) / 100);
  } else if (rank === "silver") {
    return Math.floor((amount * 3) / 100);
  }
  return 0;
}

function couponDiscount(amount, code) {
  if (!code) {
    return 0;
  }
  if (code === "WELCOME500") {
    if (amount < 3000) {
      return 0;
    }
    return 500;
  }
  if (code.startsWith("PCT")) {
    let pct = parseInt(code.slice(3), 10);
    if (pct > 20) {
      pct = 20;
    }
    return Math.floor((amount * pct) / 100);
  }
  throw new Error(`unknown coupon ${code}`);
}

function shippingFee(order, amount) {
  const weight = order.items.reduce((n, i) => n + (i.weightG ?? 500) * i.qty, 0);
  let fee;
  if (amount >= 5000 && !REMOTE_REGIONS.has(order.region)) {
    fee = 0;
  } else {
    fee = 600;
    if (weight > 5000) {
      fee += 400;
    }
    if (REMOTE_REGIONS.has(order.region)) {
      fee += 800;
    }
  }
  if (order.express) {
    fee += 500;
  }
  return fee;
}

function applyPoints(amount, points) {
  if (points <= 0) {
    return [amount, 0];
  }
  const used = Math.min(points, amount);
  return [amount - used, used];
}

function checkout(order) {
  if (!order.items.length) {
    throw new Error("empty order");
  }
  const base = subtotal(order);
  let discount = bulkDiscount(order);
  discount += memberDiscount(base - discount, order.memberRank ?? "none");
  discount += couponDiscount(base - discount, order.coupon ?? "");
  const goods = base - discount;
  let fee = shippingFee(order, goods);
  if (order.giftWrap) {
    fee += 300;
    order.notes = [...(order.notes ?? []), "gift"];
  }
  const taxed = Math.round(goods + goods * TAX_RATE);
  const [total, used] = applyPoints(taxed + fee, order.usePoints ?? 0);
  return { subtotal: base, discount, shipping: fee, pointsUsed: used, total };
}

module.exports = { checkout, couponDiscount, memberDiscount, shippingFee, subtotal };
