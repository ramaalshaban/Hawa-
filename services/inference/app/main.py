"""Hawa inference service: POST /script (LLM) and POST /tts (Arabic speech).

Run from services/inference with the env loaded:
    set -a; source ../../.env; set +a
    .venv/bin/uvicorn app.main:app --port 8001
"""
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import anthropic
import numpy as np
import scipy.io.wavfile as wavfile
from fastapi import FastAPI

from .normalize import normalize_ar
from .schemas import Dialogue, ScriptLine, ScriptRequest, ScriptResponse, TtsRequest, TtsResponse
from .voice import SAMPLE_RATE, VOICES, ArabicTts

log = logging.getLogger("hawa.inference")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

ROOT = Path(__file__).resolve().parents[3]  # repo root
TTS_DIR = ROOT / "data" / "models" / "tts"  # filled by scripts/download_models.py
SEGMENTS_DIR = ROOT / "data" / "segments"
LLM_MODEL = os.environ.get("LLM_MODEL") or "claude-haiku-5-5"  # "or": .env may define it but leave it empty
LLM_TIMEOUT_S = 15

HOST_STYLE = {
    "anchor": "مذيع أخبار رسمي وهادئ",
    "nightowl": "مذيعة ليلية ساخرة بجفاف، تتحدث عن نفسها بصيغة المؤنث",
}
PAUSE_S = 0.35  # silence between two speakers
# Rules shared by monologues and conversations. The voice only knows Standard Arabic, so no dialect;
# digits, because normalize.py knows the number grammar better than the LLM does.
FACT_RULES = (
    "علّق على الحقائق الموجودة في بيانات JSON فقط، ولا تضف أي رقم أو معلومة أو نصيحة غير موجودة فيها. "
    "اذكر كل مدينة في البيانات باسمها مع درجة حرارتها، ولا تترك أي مدينة. "
    "لا تذكر اسم المصدر ولا الوقت ولا المنطقة الزمنية، واكتب درجة الحرارة بالأرقام كما هي في البيانات، مثل 25 درجة. "
    "اكتب بالعربية الفصحى البسيطة فقط، لا بالعامية، بدون تشكيل، بدون أحرف لاتينية، بدون رموز تنسيق"
)
SYSTEM_PROMPT = (
    "أنت {style} في إذاعة اسمها هواء. اكتب نصا قصيرا للقراءة على الهواء: ثلاث جمل أو أربع "
    "وبحد أقصى خمسة وأربعين كلمة. "
    + FACT_RULES + "، وأخرج النص النهائي فقط."
)
DIALOGUE_PROMPT = (
    "اكتب حوارا قصيرا على الهواء بين مذيع ومذيعة في إذاعة اسمها هواء.\n"
    "anchor: {anchor}.\n"
    "nightowl: {nightowl}.\n"
    "من أربعة إلى ستة أسطر قصيرة بالتناوب، يبدأ anchor، وبحد أقصى أربعين كلمة للحوار كله. "
    "كل سطر يرد مباشرة على ما قاله الآخر، كأنهما يتحدثان معا فعلا. "
    "النكتة في ردة الفعل وليست في الحقيقة نفسها. "
    "لا تكتب اسم المتحدث داخل النص، وابدأ بالخبر مباشرة بدون تحية، ولا تذكر الصباح أو المساء أو الليل. "
    + FACT_RULES + "."
)

state: dict = {}
tts_lock = threading.Lock()  # one TTS inference at a time on CPU


@asynccontextmanager
async def lifespan(app: FastAPI):
    t0 = time.time()
    state["tts"] = ArabicTts(TTS_DIR)
    log.info("loaded the Arabic voice in %.1fs", time.time() - t0)
    # max_retries=0: fail fast so the fallback kicks in instead of stalling the pipeline
    state["llm"] = anthropic.Anthropic(timeout=LLM_TIMEOUT_S, max_retries=0) if os.environ.get("ANTHROPIC_API_KEY") else None
    if state["llm"] is None:
        log.warning("ANTHROPIC_API_KEY not set: /script will always use the template fallback")
    SEGMENTS_DIR.mkdir(parents=True, exist_ok=True)
    yield
    state.clear()


app = FastAPI(title="Hawa inference", lifespan=lifespan)


def _whole_numbers(value):
    """Round every float inside nested facts. The LLM rounds wrongly (21.4 -> 22), code does not."""
    if isinstance(value, float):
        return round(value)
    if isinstance(value, dict):
        return {k: _whole_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_whole_numbers(v) for v in value]
    return value


def _facts_for_llm(req: ScriptRequest) -> str:
    """Only what a host may say: no source, no timestamps, numbers already rounded."""
    facts = {"kind": req.kind, "facts": [_whole_numbers(f.data) for f in req.facts]}
    return "الحقائق:\n" + json.dumps(facts, ensure_ascii=False, indent=2)


def _city_temps(req: ScriptRequest) -> str:
    """'الرياض 21 درجة، جدة 28 درجة', or '' when the facts hold no temperatures."""
    return "، ".join(
        f"{c['city']} {round(c['temperature_2m'])} درجة"
        for f in req.facts
        for c in f.data.get("cities", [])
        if c.get("temperature_2m") is not None
    )


def _fallback_lines(req: ScriptRequest) -> list[ScriptLine]:
    """Hard-coded Arabic lines so the pipeline still runs when the LLM is down."""
    temps = _city_temps(req)
    if len(req.hosts) == 1:
        text = (
            f"الطقس الآن في المملكة، درجة الحرارة . في مشكلة بسيطة حنحلها{temps}."
            if temps
            else "أهلا بكم في إذاعة هواء."
        )
        return [ScriptLine(host=req.hosts[0], text=text)]
    return [
        ScriptLine(host="anchor", text="أهلا بكم في إذاعة هواء."),
        ScriptLine(host="nightowl", text="وأنا معكم أيضا. ما أخبار الطقس؟"),
        ScriptLine(host="anchor", text=f"درجات الحرارة الآن: {temps}." if temps else "لا توجد أرقام جديدة الآن."),
        ScriptLine(host="nightowl", text="شكرا على هذا الحماس. ابقوا معنا."),
    ]


@app.get("/health")
def health():
    return {"ok": "tts" in state, "llm": state.get("llm") is not None}


def _write_monologue(llm: anthropic.Anthropic, req: ScriptRequest, facts: str) -> list[ScriptLine]:
    host = req.hosts[0]
    r = llm.messages.create(
        model=LLM_MODEL,
        max_tokens=400,  # required by the API; Arabic costs many tokens per word
        system=SYSTEM_PROMPT.format(style=HOST_STYLE[host]),  # top-level, not a "system" message
        thinking={"type": "disabled"},
        messages=[{"role": "user", "content": facts}],
    )
    text = "".join(b.text for b in r.content if b.type == "text").strip()
    if not text:
        raise ValueError("LLM returned empty text")
    return [ScriptLine(host=host, text=text)]


def _write_dialogue(llm: anthropic.Anthropic, facts: str) -> list[ScriptLine]:
    r = llm.messages.parse(
        model=LLM_MODEL,
        max_tokens=1500,
        system=DIALOGUE_PROMPT.format(**HOST_STYLE),
        thinking={"type": "disabled"},
        messages=[{"role": "user", "content": facts}],
        output_format=Dialogue,  # the API forces this JSON shape, so no text parsing here
    )
    if r.stop_reason != "end_turn" or r.parsed_output is None:
        raise ValueError(f"no usable dialogue: {r.stop_reason}")
    lines = r.parsed_output.lines
    # The schema cannot say "both hosts, a sensible length", so check it here.
    if not 2 <= len(lines) <= 8 or {line.host for line in lines} != set(VOICES):
        raise ValueError(f"bad dialogue shape: {[line.host for line in lines]}")
    return lines


@app.post("/script", response_model=ScriptResponse)
def script(req: ScriptRequest) -> ScriptResponse:
    llm = state.get("llm")
    if llm is not None:
        try:
            facts = _facts_for_llm(req)
            lines = _write_monologue(llm, req, facts) if len(req.hosts) == 1 else _write_dialogue(llm, facts)
            return ScriptResponse(lines=lines, source="llm")
        except Exception as e:  # network, auth, rate limit, timeout, bad shape: keep the show on the air
            log.warning("LLM script failed (%s: %s), using fallback", type(e).__name__, str(e)[:200])
    return ScriptResponse(lines=_fallback_lines(req), source="fallback")


@app.post("/tts", response_model=TtsResponse)
def tts(req: TtsRequest) -> TtsResponse:
    """Speak every line in its host's voice and join them into one wav."""
    t0 = time.time()
    pause = np.zeros(round(SAMPLE_RATE * PAUSE_S), dtype=np.float32)
    parts: list[np.ndarray] = []
    for line in req.lines:
        clean = normalize_ar(line.text)
        with tts_lock:
            audio = state["tts"].speak(clean, line.host)
        if not len(audio):
            continue
        if parts:
            parts.append(pause)
        parts.append(audio)
        log.info("tts id=%s %s | %s", req.id, line.host, clean)
    if not parts:
        raise ValueError("text is empty after normalization")
    samples = np.concatenate(parts)
    samples = samples / max(1.0, float(np.abs(samples).max()))  # only turn down, so nothing clips
    wavfile.write(SEGMENTS_DIR / f"{req.id}.wav", SAMPLE_RATE, (samples * 32767).astype(np.int16))
    duration = len(samples) / SAMPLE_RATE
    log.info("tts id=%s %d lines, %.1fs audio in %.1fs", req.id, len(req.lines), duration, time.time() - t0)
    return TtsResponse(path=f"segments/{req.id}.wav", durationS=duration)
