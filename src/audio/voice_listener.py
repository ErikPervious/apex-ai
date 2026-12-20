from __future__ import annotations

from collections import deque
from collections.abc import Callable
import logging
import queue
import re
import threading
import time
import unicodedata

import numpy as np

from src.audio.player import PORTAUDIO_LOCK

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None

try:
    import speech_recognition as sr
except ImportError:  # pragma: no cover
    sr = None

logger = logging.getLogger(__name__)

VALID_VOICE_MODES = ("wake_word", "ptt", "both")

# Variacoes foneticas comuns devolvidas pelo Google STT pt-BR sob ruido de motor/volante
_WAKE_ALIASES: dict[str, tuple[str, ...]] = {
    "apex": ("apex", "apice", "apecs", "apeks", "apx", "epex", "atx", "a pecs", "alex", "apexi", "apec"),
    "engenheiro": ("engenheiro", "engenheira", "ingenheiro", "engenheiros"),
}


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    clean = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", clean).strip()


class WakeWordVoiceListener:
    """Captura de voz para o engenheiro: Wake Word ('Apex'/'Engenheiro'), Push-to-Talk ou ambos."""

    def __init__(
        self,
        wake_words: list[str] | None = None,
        on_command: Callable[[str], None] | None = None,
        on_status: Callable[[str, str], None] | None = None,
        mic_device: int | str | None = None,
        energy_threshold: float = 0.015,
        language: str = "pt-BR",
        sample_rate: int = 16000,
        mode: str = "wake_word",
        should_listen: Callable[[], bool] | None = None,
        should_pause_wake: Callable[[], bool] | None = None,
    ) -> None:
        self.wake_words = [w.strip() for w in (wake_words or ["apex", "engenheiro"]) if w.strip()] or ["apex", "engenheiro"]
        self.on_command = on_command
        self.on_status = on_status
        self.mic_device = mic_device
        self.energy_threshold = max(0.002, float(energy_threshold))
        self.language = language
        self.sample_rate = sample_rate
        self.mode = mode if mode in VALID_VOICE_MODES else "wake_word"
        self.should_listen = should_listen
        self.should_pause_wake = should_pause_wake

        self._stop_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None
        self._audio_queue: queue.Queue[tuple[bytes, bool, float, int] | None] = queue.Queue(maxsize=6)
        self._armed_until: float = 0.0
        self._last_rms: float = 0.0
        self._status: str = "disabled"
        self._last_heard: str = ""
        self._recognizer = sr.Recognizer() if sr is not None else None
        self._metrics_lock = threading.Lock()
        self._last_turn_metrics: dict[str, object] | None = None

        self._ptt_lock = threading.Lock()
        self._ptt_active = False
        self._ptt_chunks: list[bytes] = []

    @staticmethod
    def list_input_devices() -> list[dict[str, object]]:
        if sd is None:
            return []
        devices = []
        with PORTAUDIO_LOCK:
            raw_devices = list(sd.query_devices())
        for idx, dev in enumerate(raw_devices):
            if dev.get("max_input_channels", 0) > 0:
                devices.append(
                    {
                        "index": idx,
                        "name": dev["name"],
                        "default_samplerate": dev["default_samplerate"],
                    }
                )
        return devices

    @property
    def is_available(self) -> bool:
        return sd is not None and sr is not None

    @property
    def is_running(self) -> bool:
        return self._capture_thread is not None and self._capture_thread.is_alive()

    @property
    def is_ptt_active(self) -> bool:
        return self._ptt_active

    @property
    def status(self) -> str:
        return self._status

    @property
    def last_rms(self) -> float:
        return self._last_rms

    @property
    def last_heard(self) -> str:
        return self._last_heard

    def consume_last_turn_metrics(self) -> dict[str, object] | None:
        with self._metrics_lock:
            m = self._last_turn_metrics
            self._last_turn_metrics = None
            return dict(m) if m is not None else None

    def _set_status(self, state: str, detail: str = "") -> None:
        self._status = state
        if self.on_status is not None:
            try:
                self.on_status(state, detail)
            except Exception:
                pass

    def begin_ptt(self) -> None:
        if not self.is_running or self.mode not in ("ptt", "both"):
            return
        if self.should_listen is not None and not self.should_listen():
            return
        with self._ptt_lock:
            if self._ptt_active:
                return
            self._ptt_active = True
            self._ptt_chunks = []
        self._set_status("ptt_recording", "PTT ativo — fale e solte para enviar...")

    def end_ptt(self) -> None:
        utterance: bytes | None = None
        with self._ptt_lock:
            if not self._ptt_active:
                return
            self._ptt_active = False
            if self._ptt_chunks:
                utterance = b"".join(self._ptt_chunks)
                self._ptt_chunks = []

        if utterance and len(utterance) >= self.sample_rate * 2 * 0.20:
            try:
                self._audio_queue.put_nowait((utterance, True, time.monotonic(), 0))
            except queue.Full:
                pass
        else:
            self._restore_idle_status()

    def update_config(
        self,
        *,
        wake_words: list[str] | None = None,
        energy_threshold: float | None = None,
        mic_device: int | str | None = ...,
        mode: str | None = None,
    ) -> None:
        if wake_words is not None:
            self.wake_words = [w.strip() for w in wake_words if w.strip()] or ["apex", "engenheiro"]
        if energy_threshold is not None:
            self.energy_threshold = max(0.002, float(energy_threshold))
        if mode is not None and mode in VALID_VOICE_MODES:
            self.mode = mode
        if mic_device is not ... and mic_device != self.mic_device:
            self.mic_device = mic_device
            if self.is_running:
                self.stop()
                self.start()
        elif self.is_running:
            self._restore_idle_status()

    def start(self) -> bool:
        if not self.is_available:
            self._set_status("unavailable", "Instale sounddevice e SpeechRecognition")
            return False
        if self.is_running:
            return True

        self._stop_event.clear()
        self._stt_thread = threading.Thread(target=self._stt_loop, name="VoiceSTT", daemon=True)
        self._capture_thread = threading.Thread(target=self._capture_loop, name="VoiceCapture", daemon=True)
        self._stt_thread.start()
        self._capture_thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        with self._ptt_lock:
            self._ptt_active = False
            self._ptt_chunks = []
        try:
            self._audio_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=2.0)
            self._capture_thread = None
        if self._stt_thread is not None:
            self._stt_thread.join(timeout=2.0)
            self._stt_thread = None
        self._set_status("disabled", "Microfone desligado")

    def _capture_loop(self) -> None:
        assert sd is not None
        block_sec = 0.08
        blocksize = int(self.sample_rate * block_sec)
        pre_buffer: deque[bytes] = deque(maxlen=6)
        recording_chunks: list[bytes] = []
        is_recording = False
        silence_blocks = 0
        max_blocks = int(6.5 / block_sec)
        silence_limit = max(1, int(round(0.70 / block_sec)))
        max_ptt_blocks = int(12.0 / block_sec)
        noise_floor = self.energy_threshold * 0.45

        stream = None
        try:
            with PORTAUDIO_LOCK:
                stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=blocksize,
                    device=self.mic_device,
                )
                stream.start()
            self._restore_idle_status()
            while not self._stop_event.is_set():
                data, _ = stream.read(blocksize)
                if self.should_listen is not None and not self.should_listen():
                    self._last_rms = 0.0
                    is_recording = False
                    recording_chunks = []
                    pre_buffer.clear()
                    with self._ptt_lock:
                        self._ptt_active = False
                        self._ptt_chunks = []
                    continue

                pcm = data.reshape(-1)
                rms = float(np.sqrt(np.mean((pcm.astype(np.float32) / 32768.0) ** 2)))
                self._last_rms = rms
                raw = pcm.tobytes()

                with self._ptt_lock:
                    ptt_now = self._ptt_active
                    if ptt_now:
                        if not self._ptt_chunks and pre_buffer:
                            self._ptt_chunks.extend(list(pre_buffer)[-2:])
                        if len(self._ptt_chunks) < max_ptt_blocks:
                            self._ptt_chunks.append(raw)

                if ptt_now:
                    is_recording = False
                    recording_chunks = []
                    pre_buffer.clear()
                    continue

                if self.mode == "ptt":
                    pre_buffer.append(raw)
                    continue

                # Pausa gravacao de wake word enquanto o proprio engenheiro esta falando (evita gravar eco do radio)
                if self.should_pause_wake is not None and self.should_pause_wake():
                    if not is_recording:
                        pre_buffer.clear()
                    continue

                # Limiar adaptativo suave: evita travar gravando ruido constante de motor/volante sem perder voz baixa
                if not is_recording:
                    if rms < self.energy_threshold * 2.0:
                        noise_floor = noise_floor * 0.96 + rms * 0.04
                    eff_thresh = max(self.energy_threshold, min(self.energy_threshold * 2.2, noise_floor * 2.1))
                    pre_buffer.append(raw)
                    if rms >= eff_thresh:
                        is_recording = True
                        silence_blocks = 0
                        recording_chunks = list(pre_buffer)
                        self._set_status("hearing", "Captando voz...")
                else:
                    eff_thresh = max(self.energy_threshold, min(self.energy_threshold * 2.2, noise_floor * 2.1))
                    recording_chunks.append(raw)
                    if rms < eff_thresh * 0.72:
                        silence_blocks += 1
                    else:
                        silence_blocks = 0

                    if silence_blocks >= silence_limit or len(recording_chunks) >= max_blocks:
                        utterance = b"".join(recording_chunks)
                        vad_wait_sec = silence_blocks * block_sec
                        speech_end_ts = time.monotonic() - vad_wait_sec
                        is_recording = False
                        recording_chunks = []
                        pre_buffer.clear()
                        if len(utterance) >= self.sample_rate * 2 * 0.35:
                            try:
                                self._audio_queue.put_nowait(
                                    (utterance, False, speech_end_ts, int(round(vad_wait_sec * 1000)))
                                )
                            except queue.Full:
                                pass
                        else:
                            self._restore_idle_status()
        except Exception as exc:
            logger.exception("Erro no microfone: %s", exc)
            self._set_status("error", f"Erro no microfone: {exc}")
        finally:
            if stream is not None:
                with PORTAUDIO_LOCK:
                    try:
                        stream.stop()
                    finally:
                        stream.close()

    def _restore_idle_status(self) -> None:
        if self._ptt_active:
            self._set_status("ptt_recording", "PTT ativo — fale e solte para enviar...")
        elif self.mode == "ptt":
            self._set_status("ptt_idle", "Push-to-Talk pronto")
        elif time.monotonic() < self._armed_until:
            self._set_status("armed", "Aguardando seu comando...")
        else:
            self._set_status("listening", f"Ouvindo '{self.wake_words[0]}'...")

    def _extract_after_wake_word(self, transcript: str) -> tuple[bool, str]:
        norm_text = _norm(transcript)
        candidates: list[str] = []
        for wake in self.wake_words:
            nw = _norm(wake)
            if not nw:
                continue
            candidates.append(nw)
            for alias in _WAKE_ALIASES.get(nw, ()):
                if alias not in candidates:
                    candidates.append(alias)

        for cand in candidates:
            match = re.search(rf"\b{re.escape(cand)}\b", norm_text)
            if match:
                after = norm_text[match.end() :].strip(" ,.:;!?-")
                return True, after
        return False, ""

    def _stt_loop(self) -> None:
        assert sr is not None and self._recognizer is not None
        while not self._stop_event.is_set():
            item = self._audio_queue.get()
            if item is None:
                break
            utterance, is_ptt, speech_end_ts, vad_wait_ms = item

            try:
                self._set_status("transcribing", "Reconhecendo fala...")
                audio_data = sr.AudioData(utterance, self.sample_rate, 2)
                t_stt0 = time.monotonic()
                transcript = self._recognizer.recognize_google(audio_data, language=self.language)
                stt_ms = int(round((time.monotonic() - t_stt0) * 1000))
                transcript = transcript.strip()
                self._last_heard = transcript
                if not transcript:
                    self._restore_idle_status()
                    continue

                with self._metrics_lock:
                    self._last_turn_metrics = {
                        "input_mode": "ptt" if is_ptt else "wake_word",
                        "speech_end_ts": speech_end_ts,
                        "vad_wait_ms": vad_wait_ms,
                        "stt_ms": stt_ms,
                    }

                if is_ptt:
                    # No PTT o piloto nao precisa dizer wake word; se disser por habito, limpamos o prefixo
                    found_wake, after = self._extract_after_wake_word(transcript)
                    cmd = after if (found_wake and after) else transcript
                    self._armed_until = 0.0
                    self._dispatch_command(cmd)
                    continue

                now = time.monotonic()
                found_wake, command_after = self._extract_after_wake_word(transcript)
                if found_wake:
                    if command_after:
                        self._armed_until = 0.0
                        self._dispatch_command(command_after)
                    else:
                        self._armed_until = max(now, speech_end_ts) + 8.5
                        self._set_status("armed", "Sim, piloto? Pode falar o comando...")
                        continue
                elif now < self._armed_until or speech_end_ts < self._armed_until:
                    self._armed_until = 0.0
                    self._dispatch_command(transcript)
                else:
                    logger.debug("STT ignorado (sem wake word): '%s'", transcript)
            except sr.UnknownValueError:
                pass
            except Exception as exc:
                logger.warning("Erro STT: %s", exc)
            finally:
                if time.monotonic() >= self._armed_until:
                    self._restore_idle_status()

    def _dispatch_command(self, command: str) -> None:
        self._set_status("processing", f"Comando: {command}")
        if self.on_command is not None:
            try:
                self.on_command(command)
            except Exception as exc:
                logger.warning("Erro ao processar comando de voz '%s': %s", command, exc)
        self._restore_idle_status()
