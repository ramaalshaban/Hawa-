from typing import Any
from pydantic import BaseModel


class FactSnapshot(BaseModel):
    source: str
    data: dict[str, Any] = {}


class ScriptRequest(BaseModel):
    host: str
    kind: str
    facts: list[FactSnapshot] = []


class ScriptResponse(BaseModel):
    text: str
    source: str


class TtsRequest(BaseModel):
    id: str
    text: str
    voice: str = "anchor"


class TtsResponse(BaseModel):
    path: str
    durationS: float
