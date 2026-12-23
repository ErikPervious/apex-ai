from __future__ import annotations

from abc import ABC, abstractmethod
import argparse
import asyncio
from collections import OrderedDict
from collections.abc import Iterator
import io
import os
from pathlib import Path
import threading
import time
from typing import Any
import wave

from dotenv import load_dotenv

from src.audio.alerts import FIXED_ALERTS

try:
    import aiohttp
except ImportError:  # pragma: no cover
    aiohttp = None

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None
    types = None

try:
    import av
    import edge_tts
except ImportError:  # pragma: no cover
    av = None
    edge_tts = None


DEFAULT_STYLE_INSTRUCTION = (
    "Fale em Português do Brasil com voz firme, ágil, clara e objetiva "
    "de engenheiro de corrida falando pelo rádio de equipe com o piloto na pista. "
    "Sem teatralidade exagerada, ritmo natural de rádio de corrida:"
)


class BaseTTSClient(ABC):
    """Interface comum para provedores de voz (Edge Neural TTS ou Gemini TTS)."""

    def __init__(self, voice_name: str, sample_rate: int = 24000) -> None:
        self.voice_name = voice_name
        self.sample_rate = sample_rate

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Indica se o provedor esta pronto para sintetizar voz."""

    @abstractmethod
    def synthesize_pcm(self, text: str) -> bytes:
        """Gera audio PCM 16-bit mono completo para um texto."""

    @abstractmethod
    def stream_pcm(self, text: str) -> Iterator[bytes]:
        """Faz streaming de chunks PCM 16-bit mono."""

    def save_wav(self, pcm_bytes: bytes, output_path: Path) -> Path:
        """Grava PCM 16-bit mono em arquivo .wav padrao."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 16-bit signed PCM
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm_bytes)
        return output_path

    def generate_wav(self, text: str, output_path: Path) -> Path:
        pcm = self.synthesize_pcm(text)
        return self.save_wav(pcm, output_path)

    def pregenerate_cache(
        self,
        cache_dir: Path,
        alert_ids: list[str] | None = None,
        force: bool = False,
        delay_between_calls_sec: float = 0.25,
    ) -> dict[str, Path]:
        """Pre-gera arquivos .wav locais para os alertas fixos do Caminho 1."""
        cache_dir.mkdir(parents=True, exist_ok=True)
        selected = alert_ids if alert_ids is not None else list(FIXED_ALERTS.keys())
        generated: dict[str, Path] = {}

        for idx, alert_id in enumerate(selected):
            if alert_id not in FIXED_ALERTS:
                raise KeyError(f"Alerta desconhecido: {alert_id}")
            alert = FIXED_ALERTS[alert_id]
            target = cache_dir / f"{alert.alert_id}.wav"
            if target.exists() and not force:
                generated[alert_id] = target
                continue

            self.generate_wav(alert.text, target)
            generated[alert_id] = target
            if delay_between_calls_sec > 0 and idx < len(selected) - 1:
                time.sleep(delay_between_calls_sec)

        return generated


class EdgeTTSClient(BaseTTSClient):
    """Cliente de voz neural gratuita (Microsoft Edge TTS) com loop persistente, keep-alive e cache LRU."""

    def __init__(
        self,
        voice_name: str = "pt-BR-AntonioNeural",
        rate: str = "+18%",
        pitch: str = "+0Hz",
        sample_rate: int = 24000,
        cache_max_entries: int = 64,
    ) -> None:
        super().__init__(voice_name=voice_name, sample_rate=sample_rate)
        self.rate = rate
        self.pitch = pitch
        self._cache_max_entries = max(0, int(cache_max_entries))
        self._cache_lock = threading.Lock()
        self._pcm_cache: OrderedDict[tuple[str, str, str, str], bytes] = OrderedDict()
        self._loop_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._connector: object | None = None

    @property
    def is_configured(self) -> bool:
        return edge_tts is not None and av is not None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is not None and self._loop.is_running():
                return self._loop
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def _runner() -> None:
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            t = threading.Thread(target=_runner, name="EdgeTTSLoop", daemon=True)
            t.start()
            ready.wait(timeout=2.0)
            self._loop = loop
            self._loop_thread = t
            self._connector = None
            return loop

    async def _fetch_mp3(self, text: str) -> bytes:
        assert edge_tts is not None
        # force_close=True evita reuso de sockets WebSocket/TCP ja encerrados pela Microsoft
        # (que causavam picos de 3s-7s por timeout/retry), mantendo cache DNS de 5 minutos.
        if aiohttp is not None and (self._connector is None or getattr(self._connector, "closed", True)):
            self._connector = aiohttp.TCPConnector(limit=4, force_close=True, ttl_dns_cache=300)
        comm = edge_tts.Communicate(
            text.strip(),
            voice=self.voice_name,
            rate=self.rate,
            pitch=self.pitch,
            connector=self._connector if aiohttp is not None else None,
            connect_timeout=8,
            receive_timeout=15,
            max_retries=3,
            retry_delay=0.4,
        )
        chunks: list[bytes] = []
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)

    def _decode_mp3_to_pcm(self, mp3_bytes: bytes) -> bytes:
        assert av is not None
        if not mp3_bytes:
            raise RuntimeError("Edge TTS retornou audio vazio.")
        container = av.open(io.BytesIO(mp3_bytes), format="mp3")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=self.sample_rate)
        pcm_parts: list[bytes] = []
        for frame in container.decode(audio=0):
            for rframe in resampler.resample(frame):
                pcm_parts.append(rframe.to_ndarray().tobytes())
        return b"".join(pcm_parts)

    def synthesize_pcm(self, text: str) -> bytes:
        if not self.is_configured:
            raise RuntimeError("Pacotes 'edge-tts' e 'av' necessarios. Rode: pip install edge-tts av")
        norm_text = text.strip()
        cache_key = (self.voice_name, self.rate, self.pitch, norm_text)
        if self._cache_max_entries > 0:
            with self._cache_lock:
                cached = self._pcm_cache.get(cache_key)
                if cached is not None:
                    self._pcm_cache.move_to_end(cache_key)
                    return cached

        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(self._fetch_mp3(norm_text), loop)
        mp3_bytes = fut.result(timeout=20.0)
        pcm = self._decode_mp3_to_pcm(mp3_bytes)

        if self._cache_max_entries > 0 and pcm:
            with self._cache_lock:
                self._pcm_cache[cache_key] = pcm
                self._pcm_cache.move_to_end(cache_key)
                while len(self._pcm_cache) > self._cache_max_entries:
                    self._pcm_cache.popitem(last=False)
        return pcm

    def stream_pcm(self, text: str) -> Iterator[bytes]:
        pcm = self.synthesize_pcm(text)
        chunk_size = self.sample_rate * 2 // 5  # blocos de ~200 ms
        for i in range(0, len(pcm), chunk_size):
            yield pcm[i : i + chunk_size]


class GeminiTTSClient(BaseTTSClient):
    """Cliente Gemini TTS para streaming de voz e pre-geracao de cache .wav local."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.5-flash-preview-tts",
        voice_name: str = "Orus",
        sample_rate: int = 24000,
        style_instruction: str = DEFAULT_STYLE_INSTRUCTION,
    ) -> None:
        super().__init__(voice_name=voice_name, sample_rate=sample_rate)
        load_dotenv()
        self._api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.model = model
        self.style_instruction = style_instruction
        self._client = None

    @property
    def is_configured(self) -> bool:
        return bool(
            genai is not None
            and self._api_key
            and self._api_key != "sua_chave_aqui"
        )

    def _get_client(self):
        if genai is None or types is None:
            raise RuntimeError("Pacote 'google-genai' nao instalado. Rode: pip install google-genai")
        if not self.is_configured:
            raise RuntimeError(
                "GEMINI_API_KEY nao configurada. Copie .env.example para .env e informe sua chave."
            )
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def _build_config(self):
        assert types is not None
        return types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.voice_name,
                    )
                )
            ),
        )

    def _format_prompt(self, text: str) -> str:
        return f"{self.style_instruction}\n\n{text.strip()}"

    @staticmethod
    def _extract_audio_bytes(response) -> bytes:
        chunks: list[bytes] = []
        candidates = getattr(response, "candidates", None) or []
        for cand in candidates:
            content = getattr(cand, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                inline = getattr(part, "inline_data", None)
                if inline and getattr(inline, "data", None):
                    data = inline.data
                    if isinstance(data, (bytes, bytearray)):
                        chunks.append(bytes(data))
        return b"".join(chunks)

    def synthesize_pcm(self, text: str) -> bytes:
        client = self._get_client()
        response = client.models.generate_content(
            model=self.model,
            contents=self._format_prompt(text),
            config=self._build_config(),
        )
        pcm = self._extract_audio_bytes(response)
        if not pcm:
            raise RuntimeError("A API Gemini TTS nao retornou dados de audio.")
        return pcm

    def stream_pcm(self, text: str) -> Iterator[bytes]:
        client = self._get_client()
        stream = client.models.generate_content_stream(
            model=self.model,
            contents=self._format_prompt(text),
            config=self._build_config(),
        )
        yielded_any = False
        for chunk in stream:
            data = self._extract_audio_bytes(chunk)
            if data:
                yielded_any = True
                yield data
        if not yielded_any:
            raise RuntimeError("Stream Gemini TTS encerrou sem retornar audio.")


def create_tts_client(settings: dict[str, Any] | None = None, provider: str | None = None) -> BaseTTSClient:
    """Fabrica o provedor de TTS configurado ('edge', 'gemini' ou 'auto')."""
    cfg = settings or {}
    audio_cfg = cfg.get("audio", {})
    ai_cfg = cfg.get("ai", {})

    chosen = (provider or audio_cfg.get("tts_provider") or "edge").lower()
    sample_rate = int(audio_cfg.get("sample_rate", 24000))

    if chosen == "gemini":
        return GeminiTTSClient(
            model=str(ai_cfg.get("tts_model", "gemini-2.5-flash-preview-tts")),
            voice_name=str(ai_cfg.get("tts_voice", "Orus")),
            sample_rate=sample_rate,
        )

    if chosen == "auto":
        gem = GeminiTTSClient(
            model=str(ai_cfg.get("tts_model", "gemini-2.5-flash-preview-tts")),
            voice_name=str(ai_cfg.get("tts_voice", "Orus")),
            sample_rate=sample_rate,
        )
        if gem.is_configured:
            return gem

    return EdgeTTSClient(
        voice_name=str(audio_cfg.get("edge_voice", "pt-BR-AntonioNeural")),
        rate=str(audio_cfg.get("edge_rate", "+18%")),
        sample_rate=sample_rate,
    )


def main() -> None:
    from src.telemetry.monitor import load_settings

    parser = argparse.ArgumentParser(description="Gerador de cache e teste de voz (Edge Neural / Gemini TTS)")
    parser.add_argument("--config", type=Path, default=Path("config/settings.yaml"), help="Arquivo settings.yaml")
    parser.add_argument("--provider", choices=("edge", "gemini", "auto"), default=None, help="Provedor de voz")
    parser.add_argument("--generate-cache", action="store_true", help="Pre-gera todos os .wav em cache/audio")
    parser.add_argument("--force", action="store_true", help="Sobrescreve arquivos .wav existentes")
    parser.add_argument("--cache-dir", type=Path, default=None, help="Diretorio do cache .wav")
    parser.add_argument("--voice", default=None, help="Nome da voz")
    parser.add_argument("--rate", default=None, help="Velocidade da fala no Edge TTS (ex: +40%%)")
    parser.add_argument("--say", type=str, default=None, help="Fala uma frase agora")
    args = parser.parse_args()

    settings = load_settings(args.config)
    audio_cfg = settings.get("audio", {})
    cache_dir = args.cache_dir or Path(audio_cfg.get("cache_dir", "cache/audio"))
    provider = args.provider or audio_cfg.get("tts_provider", "edge")

    if provider == "edge":
        tts: BaseTTSClient = EdgeTTSClient(
            voice_name=args.voice or str(audio_cfg.get("edge_voice", "pt-BR-AntonioNeural")),
            rate=args.rate or str(audio_cfg.get("edge_rate", "+18%")),
            sample_rate=int(audio_cfg.get("sample_rate", 24000)),
        )
    elif provider == "gemini":
        tts = GeminiTTSClient(
            voice_name=args.voice or str(settings.get("ai", {}).get("tts_voice", "Orus")),
            sample_rate=int(audio_cfg.get("sample_rate", 24000)),
        )
    else:
        tts = create_tts_client(settings=settings, provider="auto")

    if not tts.is_configured:
        print(f"ERRO: Provedor '{provider}' nao esta configurado.")
        raise SystemExit(1)

    if args.generate_cache:
        extra = f", rate={tts.rate}" if isinstance(tts, EdgeTTSClient) else ""
        print(f"Pre-gerando {len(FIXED_ALERTS)} alertas em {cache_dir} (voz={tts.voice_name}{extra})...")
        files = tts.pregenerate_cache(cache_dir, force=args.force)
        for alert_id, path in files.items():
            print(f"  [OK] {alert_id} -> {path}")

    if args.say:
        from src.audio.alerts import AlertPriority
        from src.audio.player import AudioPlayer

        with AudioPlayer(
            tts_client=tts,
            cache_dir=cache_dir,
            radio_filter=bool(audio_cfg.get("radio_filter", False)),
        ) as player:
            player.enqueue_tts(args.say, priority=AlertPriority.HIGH, key="cli_say")
            player.wait_until_idle(timeout=30.0)


if __name__ == "__main__":
    main()
