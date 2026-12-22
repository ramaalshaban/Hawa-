"""Request/response shapes. Field names mirror services/api/src/contracts.ts (camelCase)."""
from typing import Any, Literal

from pydantic import BaseModel, Field

SegmentKind = Literal["weather", "news", "banter"]
Host = Literal["anchor", "nightowl"]

# Ids become file names, so only allow safe characters (blocks "../" path tricks).
SAFE_ID = r"^[A-Za-z0-9_-]{1,100}$"


class FactSnapshot(BaseModel):
    id: str
    source: str
    takenAt: str
    data: dict[str, Any]


class ScriptLine(BaseModel):
    """One turn of speech."""
    host: Host
    text: str = Field(min_length=1)


class Dialogue(BaseModel):
    """The JSON shape Claude must return for a conversation."""
    lines: list[ScriptLine]


class ScriptRequest(BaseModel):
    kind: SegmentKind
    hosts: list[Host] = Field(min_length=1, max_length=2)  # one = monologue, two = conversation
    facts: list[FactSnapshot]


class ScriptResponse(BaseModel):
    lines: list[ScriptLine]
    lang: str = "ar"
    source: Literal["llm", "fallback"]  # lets the worker/logs see when the template was used


class TtsRequest(BaseModel):
    id: str = Field(pattern=SAFE_ID)
    lines: list[ScriptLine] = Field(min_length=1, max_length=12)  # spoken in order, one wav


class TtsResponse(BaseModel):
    path: str  # relative to data/, served by the API under /media
    durationS: float
