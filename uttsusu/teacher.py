"""AivisSpeech Engine client (VOICEVOX-compatible HTTP API).

Stdlib only. The opener is injectable so tests never touch the network.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

DEFAULT_ENGINE_URL = "http://127.0.0.1:10101"


class TeacherError(RuntimeError):
    pass


class AivisSpeechClient:
    """Teacher TTS boundary: text -> (wav bytes, audio_query dict)."""

    def __init__(self, base_url: str = DEFAULT_ENGINE_URL, opener=None,
                 timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self._opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def _request(self, method: str, path: str, params: dict | None = None,
                 body: bytes | None = None) -> bytes:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url, data=body, method=method,
            headers={"Content-Type": "application/json"} if body else {})
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                return resp.read()
        except OSError as e:
            raise TeacherError(
                f"AivisSpeech Engineに接続できません ({url}): {e}. "
                "エンジンが起動しているか確認してください") from e

    def speakers(self) -> list[dict]:
        return json.loads(self._request("GET", "/speakers"))

    def audio_query(self, text: str, speaker: int) -> dict:
        raw = self._request("POST", "/audio_query",
                            {"text": text, "speaker": speaker})
        return json.loads(raw)

    def synthesis(self, query: dict, speaker: int) -> bytes:
        body = json.dumps(query, ensure_ascii=False).encode("utf-8")
        return self._request("POST", "/synthesis",
                             {"speaker": speaker}, body=body)

    def synthesize(self, text: str, speaker: int) -> tuple[bytes, dict]:
        query = self.audio_query(text, speaker)
        return self.synthesis(query, speaker), query
