// Package shop is a small online-shop checkout (sample subject for kiriwake).
package shop

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
)

const taxRate = 0.10

var remoteRegions = map[string]bool{"okinawa": true, "hokkaido": true}

type Item struct {
	SKU      string
	Price    int
	Qty      int
	WeightG  int
	Category string
}

type Order struct {
	Items      []Item
	Region     string
	MemberRank string
	Coupon     string
	GiftWrap   bool
	UsePoints  int
	Express    bool
	Notes      []string
}

type Result struct {
	Subtotal, Discount, Shipping, PointsUsed, Total int
}

func Subtotal(o *Order) (int, error) {
	total := 0
	for _, it := range o.Items {
		if it.Qty <= 0 {
			return 0, fmt.Errorf("bad qty for %s", it.SKU)
		}
		total += it.Price * it.Qty
	}
	return total, nil
}

func BulkDiscount(o *Order) int {
	foodQty, foodTotal := 0, 0
	for _, it := range o.Items {
		if it.Category == "food" {
			foodQty += it.Qty
			foodTotal += it.Price * it.Qty
		}
	}
	if foodQty >= 10 {
		return foodTotal / 10
	}
	return 0
}

func MemberDiscount(amount int, rank string) int {
	switch rank {
	case "gold":
		return amount * 5 / 100
	case "silver":
		return amount * 3 / 100
	}
	return 0
}

func CouponDiscount(amount int, code string) (int, error) {
	if code == "" {
		return 0, nil
	}
	if code == "WELCOME500" {
		if amount < 3000 {
			return 0, nil
		}
		return 500, nil
	}
	if strings.HasPrefix(code, "PCT") {
		pct, err := strconv.Atoi(code[3:])
		if err != nil {
			return 0, err
		}
		if pct > 20 {
			pct = 20
		}
		return amount * pct / 100, nil
	}
	return 0, errors.New("unknown coupon " + code)
}

func ShippingFee(o *Order, amount int) int {
	weight := 0
	for _, it := range o.Items {
		w := it.WeightG
		if w == 0 {
			w = 500
		}
		weight += w * it.Qty
	}
	var fee int
	if amount >= 5000 && !remoteRegions[o.Region] {
		fee = 0
	} else {
		fee = 600
		if weight > 5000 {
			fee += 400
		}
		if remoteRegions[o.Region] {
			fee += 800
		}
	}
	if o.Express {
		fee += 500
	}
	return fee
}

func Checkout(o *Order) (Result, error) {
	if len(o.Items) == 0 {
		return Result{}, errors.New("empty order")
	}
	base, err := Subtotal(o)
	if err != nil {
		return Result{}, err
	}
	discount := BulkDiscount(o)
	discount += MemberDiscount(base-discount, o.MemberRank)
	c, err := CouponDiscount(base-discount, o.Coupon)
	if err != nil {
		return Result{}, err
	}
	discount += c
	goods := base - discount
	fee := ShippingFee(o, goods)
	if o.GiftWrap {
		fee += 300
		o.Notes = append(o.Notes, "gift")
	}
	taxed := int(float64(goods)*(1+taxRate) + 0.5)
	total := taxed + fee
	used := 0
	if o.UsePoints > 0 {
		used = min(o.UsePoints, total)
		total -= used
	}
	return Result{base, discount, fee, used, total}, nil
}
