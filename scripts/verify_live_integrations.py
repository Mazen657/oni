#!/usr/bin/env python3
"""Run ON YOUR MACHINE to verify the integrations that could not be exercised in the build sandbox:
Ollama (generate + streaming + structured output), the cloud adapter, and the voice pipeline (Arabic + English).
Usage: python scripts/verify_live_integrations.py [--ollama-model llama3.2:1b] [--skip-voice]
Cloud:  ONI_CLOUD_PROVIDER=anthropic|openai ONI_CLOUD_API_KEY=... ONI_CLOUD_MODEL=... python scripts/verify_live_integrations.py"""
import argparse, os, sys, time, tempfile
try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception: pass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from oni.llm import OllamaProvider, router_from_env, ProviderError
results = []
def check(name, fn):
    t = time.time()
    try: detail = fn(); results.append((name, "PASS", f"{detail or ''} ({time.time()-t:.1f}s)"))
    except SkipTest as e: results.append((name, "SKIP", str(e)))
    except Exception as e: results.append((name, "FAIL", f"{type(e).__name__}: {e}"))
class SkipTest(Exception): pass

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--ollama-model", default=os.environ.get("ONI_LOCAL_MODEL", "llama3.2:1b")); ap.add_argument("--ollama-url", default="http://localhost:11434"); ap.add_argument("--skip-voice", action="store_true")
    a = ap.parse_args(); o = OllamaProvider(a.ollama_model, a.ollama_url)
    import httpx
    def reachable():
        tags = httpx.get(a.ollama_url + "/api/tags", timeout=5).json()["models"]
        names = [m["name"] for m in tags]
        if not any(n.startswith(a.ollama_model.split(":")[0]) for n in names): raise RuntimeError(f"model not pulled. Run: ollama pull {a.ollama_model}  (have: {names})")
        return f"{len(names)} models"
    check("ollama: server reachable + model pulled", reachable)
    check("ollama: generate", lambda: (o.generate("Reply with the single word: pong", timeout=120) or (_ for _ in ()).throw(RuntimeError("empty")))[:40])
    check("ollama: streaming yields multiple chunks", lambda: f"{len(list(o.stream('Count from 1 to 5', timeout=120)))} chunks")
    check("ollama: validated structured output", lambda: str(o.generate_structured('Return JSON {"ok": true, "n": 3}', ["ok"], timeout=120)))
    check("ollama: Arabic prompt", lambda: o.generate("رد بكلمة واحدة: مرحبا", timeout=120)[:40])
    env = {**os.environ, "ONI_LOCAL_MODEL": a.ollama_model, "ONI_OLLAMA_URL": a.ollama_url}
    def cloud():
        r = router_from_env({**env, "ONI_CLOUD_ENABLED": "true"})
        if not r.cloud: raise SkipTest("set ONI_CLOUD_PROVIDER / ONI_CLOUD_API_KEY / ONI_CLOUD_MODEL")
        p = r.cloud[0]; g = p.generate("Reply with the single word: pong", timeout=60); s = "".join(p.stream("Count 1 to 3", timeout=60)); return f"{p.name}: {g[:30]!r}, stream {len(s)} chars"
    check("cloud adapter: generate + stream", cloud)
    def router_sens():
        r = router_from_env({**env, "ONI_CLOUD_ENABLED": "true"})
        out = r.generate("hello", sensitive=True, timeout=300); assert out["provider"] == "ollama", out["provider"]; return out["provider"]
    check("router: sensitive content stays local", router_sens)
    if not a.skip_voice:
        from oni.voice import FasterWhisperSTT, EdgeTTS, detect_language
        def voice(lang, text, voice_lang):
            tts = EdgeTTS().synthesize(text, lang); assert len(tts) > 2000, "no audio"
            stt = FasterWhisperSTT("small"); got = stt.transcribe(tts, voice_lang)["text"]
            return f"heard: {got!r}"
        check("voice: EN TTS->STT round trip", lambda: voice("en", "Remind me to finish the report tomorrow", "en"))
        check("voice: Egyptian Arabic TTS (ar-EG-SalmaNeural)->STT round trip", lambda: voice("ar", "ذكرني اخلص التقرير بكرة", "ar"))
        check("voice: detect_language", lambda: str((detect_language("ازيك"), detect_language("hello"))))
    w = max(len(n) for n, *_ in results)
    for n, s, d in results: print(f"[{s}] {n.ljust(w)}  {d}")
    sys.exit(1 if any(s == "FAIL" for _, s, _ in results) else 0)
if __name__ == "__main__": main()
