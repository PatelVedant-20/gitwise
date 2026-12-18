"""Data classes. Imports service, which imports this module: a deliberate cycle."""

from dataclasses import dataclass

from app import service


@dataclass
class Customer:
    name: str
    vip: bool = False


class Order:
    def __init__(self, customer, items):
        self.customer = customer
        self.items = items

    def total(self):
        return sum(price * qty for price, qty in self.items)

    def summary(self):
        return service.describe(self)
