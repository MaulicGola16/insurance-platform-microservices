"""Request schemas mirroring catalog.yaml. `extra="forbid"` + `strict=True`: unknown fields and type coercion
(e.g. "123" for a number, 1.5 for paise) are rejected with 400 VALIDATION_ERROR."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_SAFE = 2**53 - 1
Money = Annotated[int, Field(ge=0, le=MAX_SAFE)]
PositiveMoney = Annotated[int, Field(gt=0, le=MAX_SAFE)]
Factor = Annotated[float, Field(ge=0.1, le=10)]
ProductType = Literal["HEALTH", "MOTOR", "LIFE"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, Field(max_length=2000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProductInput(_Strict):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]{3,40}$")]
    type: ProductType
    name: Name
    description: Description | None = None


class StatusInput(_Strict):
    active: bool


class Band(_Strict):
    min: int
    max: int
    factor: Factor


class SumInsuredBand(_Strict):
    minPaise: Money
    maxPaise: Money
    factor: Factor


class PremiumRuleInput(_Strict):
    baseRatePerLakh: Money
    riskFactorBasis: Literal["AGE", "VEHICLE_AGE"]
    riskBands: Annotated[list[Band], Field(min_length=1)]
    sumInsuredBands: Annotated[list[SumInsuredBand], Field(min_length=1)]
    taxRate: Annotated[float, Field(ge=0, le=1)] | None = None


class Coverage(_Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    limit: Money
    description: Description | None = None


class AddOn(_Strict):
    code: Annotated[str, Field(min_length=1, max_length=60)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    pricePaise: Money
    description: Description | None = None


class PlanInput(_Strict):
    name: Name
    description: Description | None = None
    active: bool | None = None
    coverage: list[Coverage]
    exclusions: list[Annotated[str, Field(max_length=500)]] | None = None
    sumInsuredOptions: Annotated[list[PositiveMoney], Field(min_length=1)]
    termOptionsMonths: Annotated[list[int], Field(min_length=1)]
    addOns: list[AddOn] | None = None
    premiumRule: PremiumRuleInput


class ListQuery(_Strict):
    model_config = ConfigDict(extra="forbid", strict=False)  # query strings arrive as text
    type: ProductType | None = None
    includeInactive: Literal["true", "false"] | None = None
    page: Annotated[int, Field(ge=0)] = 0
    size: Annotated[int, Field(ge=1, le=100)] = 20
