package shop

import "testing"

func item(price, qty int) Item { return Item{SKU: "A", Price: price, Qty: qty} }

func TestBasicOrderTotal(t *testing.T) {
	r, err := Checkout(&Order{Items: []Item{item(1000, 2)}, Region: "honshu"})
	if err != nil || r.Subtotal != 2000 || r.Shipping != 600 || r.Total != 2800 {
		t.Fatalf("got %+v %v", r, err)
	}
}

func TestFreeShippingMainland(t *testing.T) {
	r, _ := Checkout(&Order{Items: []Item{item(5000, 1)}, Region: "honshu"})
	if r.Shipping != 0 {
		t.Fatalf("shipping %d", r.Shipping)
	}
}

func TestRemoteRegion(t *testing.T) {
	r, _ := Checkout(&Order{Items: []Item{item(5000, 1)}, Region: "okinawa"})
	if r.Shipping != 1400 {
		t.Fatalf("shipping %d", r.Shipping)
	}
}

func TestGoldMember(t *testing.T) {
	r, _ := Checkout(&Order{Items: []Item{item(2000, 1)}, Region: "honshu", MemberRank: "gold"})
	if r.Discount != 100 {
		t.Fatalf("discount %d", r.Discount)
	}
}

func TestCoupons(t *testing.T) {
	cases := []struct {
		amount int
		code   string
		want   int
	}{{2999, "WELCOME500", 0}, {3000, "WELCOME500", 500}, {1000, "PCT10", 100}, {1000, "PCT50", 200}}
	for _, c := range cases {
		if got, _ := CouponDiscount(c.amount, c.code); got != c.want {
			t.Errorf("%v: got %d", c, got)
		}
	}
	if _, err := CouponDiscount(1000, "BOGUS"); err == nil {
		t.Error("expected error")
	}
}

func TestPointsCannotExceedTotal(t *testing.T) {
	r, _ := Checkout(&Order{Items: []Item{item(1000, 1)}, Region: "honshu", UsePoints: 10000})
	if r.PointsUsed != 1700 || r.Total != 0 {
		t.Fatalf("got %+v", r)
	}
}
