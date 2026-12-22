"""Arabic speech: normalized text -> samples, in the voice of one host.

text -> CATT adds diacritics -> phonemes -> tiny-voca-arabic (ONNX, CPU) -> 24 kHz audio.
The model has one speaker, a woman. The night owl is that voice; the anchor is the same voice made
male by lowering its pitch AND its resonance (pitch alone sounds like a woman speaking low).
"""
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort
from scipy.signal import resample

from .vendor.catt_tashkeel import CATTEncoderDecoder
from .vendor.tiny_voca_ar import arabic_frontend
from .vendor.tiny_voca_ar.text import NothingToPronounce, phonemize

SAMPLE_RATE = 24_000
MAX_TOKENS = 500  # the model accepts 512 per call
MAX_CHARS = 800  # the diacritizer crashes above 1024 per phrase
SENTENCE_GAP_S = 0.12
LOG_F0_PER_SEMITONE = 0.058
MODEL_FILES = ("model.onnx", "encoder.onnx", "decoder.onnx")

_SENTENCE_END = re.compile(r"(?<=[.!?؟…])\s+")
_CLAUSE_END = re.compile(r"(?<=[،,;؛:])\s+")


@dataclass(frozen=True)
class Voice:
    size: float  # speaker size: 1 = the model's own voice, below 1 = bigger body, more male
    semitones: float  # pitch shift
    intonation: float  # 1 = normal, below = flatter, above = livelier
    speed: float  # 1 = normal, above = faster


VOICES = {
    "anchor": Voice(size=0.87, semitones=-10.3, intonation=0.95, speed=0.98),
    "nightowl": Voice(size=1.0, semitones=0.0, intonation=1.15, speed=1.0),
}


class ArabicTts:
    def __init__(self, model_dir: Path):
        missing = [f for f in MODEL_FILES if not (model_dir / f).exists()]
        if missing:
            raise FileNotFoundError(
                f"{missing} not in {model_dir}: run 'python scripts/download_models.py --tts-only' from the repo root"
            )
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self._session = ort.InferenceSession(
            str(model_dir / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        # The front end would download CATT by itself on first use; give it our verified files instead.
        arabic_frontend._diacritizer = CATTEncoderDecoder(
            str(model_dir / "encoder.onnx"), str(model_dir / "decoder.onnx")
        )

    def speak(self, text: str, host: str) -> np.ndarray:
        """Float samples at SAMPLE_RATE. Empty when the text has nothing to pronounce."""
        voice = VOICES[host]
        gap = np.zeros(round(SENTENCE_GAP_S * SAMPLE_RATE), dtype=np.float32)
        parts: list[np.ndarray] = []
        for sentence in _SENTENCE_END.split(text.strip()):
            for audio in self._read(sentence, voice):
                parts += [audio, gap]
        if not parts:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(parts[:-1])
        if voice.size == 1:
            return audio
        # Stretching the samples lowers pitch and resonance together; _run already sped up to compensate.
        return resample(audio, round(len(audio) / voice.size)).astype(np.float32)

    def _read(self, text: str, voice: Voice) -> list[np.ndarray]:
        if not text.strip():
            return []
        if len(text) <= MAX_CHARS:
            try:
                phones = phonemize(text)
            except NothingToPronounce:
                return []
            if len(phones) <= MAX_TOKENS:
                return [self._run(phones, voice)]
        # Too long for one call: split at commas, else in the middle.
        pieces = _CLAUSE_END.split(text)
        if len(pieces) == 1:
            words = text.split()
            if len(words) == 1:
                raise ValueError(f"word too long to pronounce: {text[:50]}")
            half = len(words) // 2
            pieces = [" ".join(words[:half]), " ".join(words[half:])]
        return [audio for piece in pieces for audio in self._read(piece, voice)]

    def _run(self, phones, voice: Voice) -> np.ndarray:
        def one(value: float) -> np.ndarray:
            return np.array([value], dtype=np.float32)

        audio, _ = self._session.run(
            None,
            {
                "tokens": np.array([phones.ids], dtype=np.int64),
                "stress": np.array([phones.stress], dtype=np.int64),
                "voice": np.array([0], dtype=np.int64),
                "speed": one(voice.speed / voice.size),
                "pitch_shift": one(voice.semitones * LOG_F0_PER_SEMITONE),
                "pitch_range": one(voice.intonation),
            },
        )
        return audio[0]
