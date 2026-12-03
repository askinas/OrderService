from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    price_cents: int = Field(gt=0)
    stock: int = Field(ge=0)
    validation_latency_ms: int = Field(default=150, ge=0, le=10000)


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    name: str
    price_cents: int
    stock: int
    is_active: bool
    validation_latency_ms: int


class CartCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)


class CartItemAdd(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1000)


class CartItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    quantity: int
    cached_price_cents: int


class CartRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: str
    status: str
    items: list[CartItemRead]


class VoucherCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    discount_type: Literal["PERCENT", "FIXED"]
    discount_value: int = Field(gt=0)
    min_order_cents: int = Field(default=0, ge=0)
    max_uses: int = Field(default=1, gt=0)
    max_uses_per_user: int = Field(default=1, gt=0)
    starts_at: datetime | None = None
    expires_at: datetime | None = None


class VoucherRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    discount_type: str
    discount_value: int
    min_order_cents: int
    max_uses: int
    max_uses_per_user: int
    used_count: int
    is_active: bool


class VoucherValidateRequest(BaseModel):
    code: str
    user_id: str
    subtotal_cents: int = Field(ge=0)


class VoucherValidateResponse(BaseModel):
    valid: bool
    code: str
    discount_cents: int
    reason: str | None = None


class CheckoutItemInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1000)


class CheckoutRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    cart_id: int | None = Field(default=None, gt=0)
    items: list[CheckoutItemInput] | None = None
    voucher_code: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_source(self) -> "CheckoutRequest":
        if self.cart_id is None and not self.items:
            raise ValueError("Either cart_id or non-empty items must be provided")
        return self


class OrderItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    sku: str
    quantity: int
    unit_price_cents: int
    line_total_cents: int


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_number: str
    user_id: str
    cart_id: int | None
    idempotency_key: str | None
    status: str
    subtotal_cents: int
    discount_cents: int
    total_cents: int
    voucher_code: str | None
    validation_duration_ms: int
    created_at: datetime
    items: list[OrderItemRead]


class AnomalyStats(BaseModel):
    total_orders: int
    duplicate_idempotency_keys: int
    extra_duplicate_orders: int
    duplicate_cart_checkouts: int
    over_redeemed_vouchers: list[dict]
    duplicate_user_voucher_redemptions: list[dict]
    products_stock_summary: list[dict]
