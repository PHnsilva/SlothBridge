from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class Platform(StrEnum):
    MERCADO_LIVRE = "mercado_livre"
    SHOPEE = "shopee"
    SHEIN = "shein"


class Status(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    UNKNOWN = "unknown"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(StrictModel):
    product_id: str
    variant_id: str | None = None
    sku: str | None = None
    title: str
    quantity: int = Field(ge=1)
    unit_price: Decimal | None = Field(default=None, ge=0)


class Order(StrictModel):
    external_id: str
    platform: Platform
    status: Status
    source_status: str
    created_at: datetime
    updated_at: datetime
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    gross_amount: Decimal | None = Field(default=None, ge=0)
    items: list[Item]

    @field_validator("created_at", "updated_at")
    @classmethod
    def aware_dates(cls, value):
        if value.tzinfo is None:
            raise ValueError("timezone is required")
        return value.astimezone(UTC)


class AuthorizeRequest(StrictModel):
    label: str = Field(min_length=1, max_length=100)


class SheinConnectionRequest(AuthorizeRequest):
    open_key_id: SecretStr
    secret_key: SecretStr

    @field_validator("open_key_id", "secret_key")
    @classmethod
    def nonempty(cls, value):
        if not value.get_secret_value().strip():
            raise ValueError("credential must not be empty")
        return value


class SyncRequest(StrictModel):
    start: datetime | None = None
    end: datetime | None = None

    @model_validator(mode="after")
    def valid_interval(self):
        for dt in (self.start, self.end):
            if dt is not None and dt.tzinfo is None:
                raise ValueError("use timestamps with timezone, e.g. 2026-10-01T00:00:00Z")
        if (self.start is None) != (self.end is None):
            raise ValueError("provide both start and end, or neither")
        if self.start is not None:
            if self.start >= self.end:
                raise ValueError("start must be before end")
            if self.end - self.start > timedelta(days=90):
                raise ValueError("each sync job is limited to 90 days")
            if self.end > datetime.now(UTC) + timedelta(minutes=5):
                raise ValueError("end must not be in the future")
        return self


def money(value) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError("invalid monetary amount")
    return number


def format_money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
