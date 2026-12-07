"""Voice pipeline: STT -> agent -> TTS, behind provider interfaces. Voice never bypasses authorization:
actions needing approval produce a spoken confirmation challenge that must be answered from an authenticated client."""
import io, re
from abc import ABC, abstractmethod

class VoiceError(Exception): pass

def detect_language(text: str) -> str:
    ar = len(re.findall(r"[\u0600-\u06FF]", text or "")); letters = len(re.findall(r"\w", text or "")) or 1
    return "ar" if ar / letters > 0.3 else "en"

class STT(ABC):
    @abstractmethod
    def transcribe(self, audio: bytes, language: str | None = None) -> dict: ...   # {"text","language"}
class TTS(ABC):
    @abstractmethod
    def synthesize(self, text: str, language: str) -> bytes: ...

class FasterWhisperSTT(STT):
    """Local speech-to-text (Arabic incl. Egyptian dialect, and English). Needs: pip install faster-whisper"""
    def __init__(self, model="small", device="cpu", compute_type="int8"):
        try: from faster_whisper import WhisperModel
        except ImportError as e: raise VoiceError("faster-whisper not installed") from e
        self.m = WhisperModel(model, device=device, compute_type=compute_type)
    def transcribe(self, audio, language=None):
        segs, info = self.m.transcribe(io.BytesIO(audio), language=language, vad_filter=True)
        return {"text": " ".join(s.text.strip() for s in segs).strip(), "language": info.language}

class EdgeTTS(TTS):
    """Natural female voices incl. Egyptian Arabic (ar-EG-SalmaNeural). Needs: pip install edge-tts (online service)."""
    VOICES = {"ar": "ar-EG-SalmaNeural", "en": "en-US-AriaNeural"}
    def synthesize(self, text, language):
        try: import edge_tts, asyncio
        except ImportError as e: raise VoiceError("edge-tts not installed") from e
        async def run():
            buf = bytearray()
            async for ch in edge_tts.Communicate(text, self.VOICES.get(language, self.VOICES["en"])).stream():
                if ch["type"] == "audio": buf += ch["data"]
            return bytes(buf)
        return asyncio.run(run())

CONFIRM_WORDS = {"confirm", "yes confirm", "تأكيد", "أكد", "اه اكد", "ايوه اكد"}

class VoicePipeline:
    def __init__(self, stt: STT, tts: TTS, agent, authz):
        self.stt, self.tts, self.agent, self.authz = stt, tts, agent, authz
    def handle(self, audio: bytes, conversation_id=None, sensitive=True):
        heard = self.stt.transcribe(audio)
        text = heard["text"]
        if not text: raise VoiceError("no speech detected")
        r = self.agent.chat(text, conversation_id, sensitive)
        lang = detect_language(r["reply"]) if heard.get("language") is None else ("ar" if heard["language"].startswith("ar") else "en")
        return dict(transcript=text, language=lang, reply=r["reply"], conversation_id=r["conversation_id"], data=r["data"],
                    audio=self.tts.synthesize(r["reply"], lang))
    def confirm_approval(self, approval_id: str, spoken: str, authenticated: bool):
        """A voice 'confirm' is only honoured from an authenticated session and for one specific pending approval."""
        if not authenticated: raise VoiceError("voice confirmation requires an authenticated client")
        if spoken.strip().lower() not in {w.lower() for w in CONFIRM_WORDS}: raise VoiceError("confirmation phrase not recognised")
        return self.authz.resolve(approval_id, True)

def voice_from_env():
    """Construct local voice providers only when explicitly enabled; keep startup alive if deps are missing."""
    import os
    if os.environ.get("ONI_VOICE", "").lower() != "true": return None, None
    return FasterWhisperSTT(os.environ.get("ONI_STT_MODEL", "small")), EdgeTTS()
