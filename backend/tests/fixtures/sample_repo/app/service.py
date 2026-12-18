"""Order processing. Deliberately branchy: the complexity hotspot of the sample repo."""

from app.models import Customer, Order
from app.utils import clamp, slugify


def process(order, mode="standard", coupon=None, region="eu"):
    if order is None:
        return None
    total = order.total()
    discount = 0.0
    if mode == "standard":
        if total > 1000:
            discount = 0.10
        elif total > 500:
            discount = 0.05
        elif total > 100:
            discount = 0.02
    elif mode == "express":
        if total > 1000:
            discount = 0.08
        elif total > 300:
            discount = 0.03
    elif mode == "wholesale":
        discount = 0.20 if total > 5000 else 0.15
    else:
        raise ValueError(mode)
    if coupon and coupon.startswith("VIP") and order.customer.vip:
        discount += 0.05
    elif coupon == "WELCOME":
        discount += 0.02
    for price, qty in order.items:
        if qty <= 0 or price < 0:
            raise ValueError("bad line")
        if qty > 100 and region == "eu":
            discount += 0.01
    if region == "us" or region == "ca":
        total *= 1.07
    elif region == "uk":
        total *= 1.2
    return round(total * (1 - clamp(discount, 0, 0.5)), 2)


def describe(order: Order) -> str:
    return f"{slugify(order.customer.name)}: {len(order.items)} items"


def refund(order, reason):
    if not reason:
        return 0
    if order.customer.vip:
        return order.total()
    return order.total() * 0.9


class Ledger:
    def __init__(self):
        self.entries = []

    def add(self, customer: Customer, amount):
        self.entries.append((customer.name, amount))

    def balance(self):
        return sum(amount for _, amount in self.entries)
