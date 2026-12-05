const { checkout, couponDiscount } = require("../src/checkout");

const item = (o) => ({ sku: "A", price: 1000, qty: 1, ...o });

test("basic order total", () => {
  const r = checkout({ items: [item({ qty: 2 })], region: "honshu" });
  expect(r.subtotal).toBe(2000);
  expect(r.shipping).toBe(600);
  expect(r.total).toBe(2800);
});

test("free shipping at 5000 on mainland", () => {
  const r = checkout({ items: [item({ price: 5000 })], region: "honshu" });
  expect(r.shipping).toBe(0);
});

test("remote region never free shipping", () => {
  const r = checkout({ items: [item({ price: 5000 })], region: "okinawa" });
  expect(r.shipping).toBe(1400);
});

test("bulk food discount at 10 items", () => {
  const r = checkout({ items: [item({ price: 100, qty: 10, category: "food" })], region: "honshu" });
  expect(r.discount).toBe(100);
});

test("gold member discount", () => {
  const r = checkout({ items: [item({ price: 2000 })], region: "honshu", memberRank: "gold" });
  expect(r.discount).toBe(100);
});

test("coupons", () => {
  expect(couponDiscount(2999, "WELCOME500")).toBe(0);
  expect(couponDiscount(3000, "WELCOME500")).toBe(500);
  expect(couponDiscount(1000, "PCT10")).toBe(100);
  expect(couponDiscount(1000, "PCT50")).toBe(200);
  expect(() => couponDiscount(1000, "BOGUS")).toThrow();
});

describe("gift options", () => {
  test("gift wrap adds fee and note", () => {
    const order = { items: [item()], region: "honshu", giftWrap: true };
    const r = checkout(order);
    expect(r.shipping).toBe(900);
    expect(order.notes).toContain("gift");
  });
});

test("points cannot exceed total", () => {
  const r = checkout({ items: [item()], region: "honshu", usePoints: 10000 });
  expect(r.pointsUsed).toBe(1700);
  expect(r.total).toBe(0);
});
