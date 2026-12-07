# Voice
- **Phone** (`mobile/lib/core/voice.dart`): on-device STT (`speech_to_text`, locale `ar_EG` preferred) and TTS (`flutter_tts`, prefers a female voice). Spoken approvals call `POST /voice/confirm` (authenticated); a voice command never bypasses authorization.
- **Server pipeline** (`oni/voice.py`): `FasterWhisperSTT` (local, Arabic+English) and `EdgeTTS` (`ar-EG-SalmaNeural` Egyptian female / `en-US-AriaNeural`, needs internet). Enable with `pip install -e .[voice]` and `ONI_VOICE=true` (optional `ONI_STT_MODEL`, default `small`). Endpoint: `POST /api/v1/voice/chat` (raw audio body) → transcript, reply, `audio_b64`.
- Verify on your machine: `python scripts/verify_live_integrations.py` (round-trips English and Egyptian Arabic through TTS→STT).
