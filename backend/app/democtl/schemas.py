import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

VisitAction = Literal["window", "accept", "visited", "no_show", "no_reply", "quote"]
DealAction = Literal["dates", "final"]


class DemoProjectOut(BaseModel):
    """조종할 공사 한 줄"""

    id: uuid.UUID
    code: str
    title: str | None
    owner_email: str
    owner_name: str
    trades: list[str]
    created_at: datetime


class DemoActionOut(BaseModel):
    key: str = Field(description="단추 열쇠 (POST 주소 끝)")
    label: str
    hint: str = Field(description="누르면 무엇이 바뀌는지 한 줄")


class DemoRowOut(BaseModel):
    """업체 한 곳의 실측 요청 또는 확정 건"""

    kind: Literal["visit", "deal"]
    id: uuid.UUID
    trade: str
    vendor_name: str
    vendor_email: str | None
    state: str = Field(description="지금 상태 (한국어)")
    day: date | None = Field(default=None, description="실측 날 · 공사 시작일")
    half: str | None = Field(default=None, description="실측 반나절 (오전 · 오후)")
    end: date | None = Field(default=None, description="공사 끝나는 날")
    actions: list[DemoActionOut]


class DemoBoardOut(BaseModel):
    project: DemoProjectOut
    rows: list[DemoRowOut]


class DemoActOut(BaseModel):
    message: str = Field(description="한 일 · 고객 화면에서 이어서 할 일")
    board: DemoBoardOut
