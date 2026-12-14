from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..services.calculations import discount_cap, safety_margin, upside
from ..services.jsonutil import json_ready

router = APIRouter(prefix="/valuation", tags=["valuation"])


class SimpleValuation(BaseModel):
    price: Decimal = Field(gt=0)
    anchor: Decimal
    required_discount: Decimal = Field(default=Decimal("0.2"), ge=0, lt=1)


@router.post("/calculate")
def calculate(payload: SimpleValuation):
    return json_ready({"margin": safety_margin(payload.price, payload.anchor), "upside": upside(payload.price, payload.anchor), "cap": discount_cap(payload.anchor, payload.required_discount), "warning": None if payload.anchor > 0 else "主锚非正，估值不适用"})
