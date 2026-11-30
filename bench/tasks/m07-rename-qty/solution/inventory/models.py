from dataclasses import dataclass


@dataclass
class Item:
    sku: str
    name: str
    quantity: int
    unit_price: int  # cents

    @property
    def qty(self) -> int:
        """Deprecated alias kept for one release."""
        return self.quantity
