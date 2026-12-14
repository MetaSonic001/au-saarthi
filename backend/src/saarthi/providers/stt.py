"""Speech to text through an OpenAI-compatible /audio/transcriptions endpoint (Groq Whisper locally)."""

from __future__ import annotations

import httpx

from saarthi.config import Settings


class STTError(RuntimeError):
    pass


class SpeechToText:
    def __init__(self, settings: Settings) -> None:
        key = settings.stt_api_key or settings.llm_api_key
        self.enabled = settings.stt_provider != "disabled" and key is not None
        self.model = settings.stt_model
        self.max_bytes = settings.stt_max_bytes
        self._client = (
            httpx.AsyncClient(
                base_url=(settings.stt_base_url or settings.llm_base_url).rstrip("/"),
                headers={"Authorization": f"Bearer {key.get_secret_value()}"} if key else {},
                timeout=httpx.Timeout(30, connect=5),
            )
            if self.enabled
            else None
        )

    async def transcribe(self, audio: bytes, filename: str, content_type: str, language_hint: str | None = None) -> str:
        if not self._client:
            raise STTError("speech to text is disabled")
        if len(audio) > self.max_bytes:
            raise STTError("audio too long")
        data = {"model": self.model, "response_format": "json", "temperature": "0"}
        # Whisper handles Hindi and code-mixed speech; a prompt nudges it to keep Hinglish in Roman script.
        data["prompt"] = "AU Small Finance Bank. FD, RD, savings account, interest rate, kitna hai, kaise kholein."
        if language_hint in ("hi",):
            data["language"] = "hi"
        r = await self._client.post("/audio/transcriptions", data=data, files={"file": (filename, audio, content_type)})
        if r.status_code >= 400:
            raise STTError(f"transcription failed: HTTP {r.status_code}")
        return str(r.json().get("text", "")).strip()

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()
