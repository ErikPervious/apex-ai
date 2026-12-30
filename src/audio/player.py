from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
import io
import itertools
import logging
from pathlib import Path
import queue
import re
import threading
import time
import wave

import numpy as np

from src.audio.alerts import AlertPriority, FIXED_ALERTS
from src.audio.radio_fx import apply_radio_filter, make_squelch_click
from src.audio.tts_client import BaseTTSClient

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None

logger = logging.getLogger(__name__)

# PortAudio nao e thread-safe para abrir/fechar streams e consultar dispositivos em paralelo no Windows.
PORTAUDIO_LOCK = threading.Lock()


@dataclass(order=True)
class _QueuedAudio:
    priority: int
    seq: int
    key: str = field(compare=False)
    category: str = field(compare=False)
    cooldown_sec: float = field(compare=False)
    kind: str = field(compare=False)  # "wav" | "pcm" | "tts_stream"
    wav_path: Path | None = field(default=None, compare=False)
    pcm_bytes: bytes | None = field(default=None, compare=False)
    text: str | None = field(default=None, compare=False)
    sample_rate: int = field(default=24000, compare=False)
    on_audio_ready: Callable[[int], None] | None = field(default=None, compare=False)
    created_at: float = field(default_factory=time.monotonic, compare=False)
    max_age_sec: float | None = field(default=None, compare=False)
    enqueued_gen: int = field(default=0, compare=False)


class AudioPlayer:
    """Fila de reproducao de audio com prioridade, cooldown e suporte a streaming no Windows."""

    def __init__(
        self,
        output_device: int | str | None = None,
        sample_rate: int = 24000,
        global_cooldown_sec: float = 4.0,
        cache_dir: Path = Path("cache/audio"),
        tts_client: BaseTTSClient | None = None,
        radio_filter: bool = False,
        dry_run: bool = False,
        on_play_callback: Callable[[str, str], None] | None = None,
        volume: float = 1.0,
    ) -> None:
        self.output_device = output_device
        self.sample_rate = sample_rate
        self.global_cooldown_sec = max(0.0, global_cooldown_sec)
        self.cache_dir = cache_dir
        self.tts_client = tts_client
        self.radio_filter = radio_filter
        self.dry_run = dry_run
        self.on_play_callback = on_play_callback
        clamped_vol = max(0.0, min(1.0, float(volume)))
        self._volume: float = clamped_vol
        self._last_nonzero_volume: float = clamped_vol if clamped_vol > 0.01 else 0.85
        self._output_rms: float = 0.0

        self._queue: queue.PriorityQueue[_QueuedAudio | None] = queue.PriorityQueue()
        self._seq = itertools.count()
        self._lock = threading.Lock()
        self._pending_keys: set[str] = set()
        self._last_played_by_key: dict[str, float] = {}
        self._last_global_play: float = 0.0
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._is_speaking = False
        self._speech_gen: int = 0
        self._active_cancel_event: threading.Event | None = None
        self._current_text: str = ""
        self._directsound_active: bool = False
        self._played_log: list[tuple[float, str, AlertPriority]] = []

    @staticmethod
    def list_output_devices() -> list[dict[str, object]]:
        if sd is None:
            return []
        devices = []
        with PORTAUDIO_LOCK:
            raw_devices = list(sd.query_devices())
        for idx, dev in enumerate(raw_devices):
            if dev.get("max_output_channels", 0) > 0:
                devices.append(
                    {
                        "index": idx,
                        "name": dev["name"],
                        "default_samplerate": dev["default_samplerate"],
                    }
                )
        return devices

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    @property
    def current_text(self) -> str:
        return self._current_text

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def volume_pct(self) -> int:
        return int(round(self._volume * 100))

    @property
    def output_rms(self) -> float:
        return self._output_rms

    def set_volume_pct(self, pct: int) -> int:
        clamped = max(0, min(100, int(round(pct))))
        self._volume = clamped / 100.0
        if clamped > 0:
            self._last_nonzero_volume = self._volume
        else:
            self._output_rms = 0.0
        return clamped

    def toggle_mute(self) -> int:
        if self._volume > 0.001:
            self._last_nonzero_volume = self._volume
            self._volume = 0.0
            self._output_rms = 0.0
            return 0
        restored = max(0.1, min(1.0, self._last_nonzero_volume))
        self._volume = restored
        return int(round(restored * 100))

    @property
    def played_history(self) -> list[tuple[float, str, AlertPriority]]:
        with self._lock:
            return list(self._played_log)

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop_event.clear()
        self._worker = threading.Thread(target=self._run_loop, name="RaceEngineerAudio", daemon=True)
        self._worker.start()

    def _is_aborted(self, cancel_event: threading.Event | None = None) -> bool:
        return self._stop_event.is_set() or (cancel_event is not None and cancel_event.is_set())

    def interrupt_speech(self, clear_pending: bool = True) -> bool:
        """Interrompe imediatamente a fala atual e descarta itens pendentes nao criticos."""
        kept: list[_QueuedAudio | None] = []
        with self._lock:
            self._speech_gen += 1
            was_active = self._is_speaking
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            if clear_pending:
                while True:
                    try:
                        q_item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if (
                        q_item is None
                        or q_item.kind == "stop"
                        or q_item.priority == int(AlertPriority.CRITICAL)
                    ):
                        kept.append(q_item)
                    else:
                        self._pending_keys.discard(q_item.key)
                        was_active = True
                    self._queue.task_done()
                for k_item in kept:
                    self._queue.put(k_item)

        self._output_rms = 0.0
        if winsound is not None and not self.dry_run:
            try:
                winsound.PlaySound(None, 0)
            except Exception:
                pass
        if sd is not None and not self.dry_run and self._directsound_active:
            try:
                sd.stop()
            except Exception:
                pass
        return was_active

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        with self._lock:
            self._speech_gen += 1
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
        if winsound is not None and not self.dry_run:
            try:
                winsound.PlaySound(None, 0)
            except Exception:
                pass
        if sd is not None and not self.dry_run and self._directsound_active:
            try:
                sd.stop()
            except Exception:
                pass
        self._queue.put(
            _QueuedAudio(
                priority=-999,
                seq=next(self._seq),
                key="__STOP__",
                category="system",
                cooldown_sec=0.0,
                kind="stop",
            )
        )
        if self._worker is not None:
            self._worker.join(timeout=timeout)
            self._worker = None

    def __enter__(self) -> AudioPlayer:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()

    def wait_until_idle(self, timeout: float | None = None) -> bool:
        """Aguarda a fila esvaziar completamente."""
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        while self._queue.unfinished_tasks > 0:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def _can_enqueue(
        self,
        key: str,
        priority: AlertPriority,
        cooldown_sec: float,
        bypass_global_cooldown: bool = False,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            if key in self._pending_keys:
                return False
            last_key = self._last_played_by_key.get(key)
            if cooldown_sec > 0 and last_key is not None and (now - last_key) < cooldown_sec:
                return False
            # Alertas CRITICAL/HIGH disparam uma unica vez nas regras: descarta-los aqui os perderia de vez.
            # Respostas solicitadas diretamente pelo piloto tambem ignoram o cooldown global.
            if (
                not bypass_global_cooldown
                and priority > AlertPriority.HIGH
                and self._last_global_play > 0
                and (now - self._last_global_play) < self.global_cooldown_sec
            ):
                return False
            self._pending_keys.add(key)
            return True

    def enqueue_alert(self, alert_id: str, fallback_to_tts: bool = True) -> bool:
        """Enfileira um alerta fixo do catalogo sempre usando a voz ativa do engenheiro."""
        alert = FIXED_ALERTS.get(alert_id)
        if alert is None:
            raise KeyError(f"Alerta desconhecido: {alert_id}")

        active_voice = str(getattr(self.tts_client, "voice_name", "") or "").strip()
        wav_path: Path | None = None
        if active_voice:
            voice_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", active_voice).strip("_")
            voice_wav = self.cache_dir / voice_slug / f"{alert.alert_id}.wav"
            if voice_wav.exists():
                wav_path = voice_wav
            elif active_voice == "pt-BR-AntonioNeural":
                legacy_wav = self.cache_dir / f"{alert.alert_id}.wav"
                if legacy_wav.exists():
                    wav_path = legacy_wav
        else:
            legacy_wav = self.cache_dir / f"{alert.alert_id}.wav"
            if legacy_wav.exists():
                wav_path = legacy_wav

        if wav_path is not None:
            return self.enqueue_wav(
                wav_path=wav_path,
                key=alert.alert_id,
                priority=alert.priority,
                cooldown_sec=alert.cooldown_sec,
                category=alert.category,
                label=alert.text,
            )

        if fallback_to_tts and self.tts_client is not None and self.tts_client.is_configured:
            return self.enqueue_tts(
                text=alert.text,
                key=alert.alert_id,
                priority=alert.priority,
                cooldown_sec=alert.cooldown_sec,
                category=alert.category,
            )

        if self.dry_run:
            return self.enqueue_pcm(
                pcm_bytes=b"",
                key=alert.alert_id,
                priority=alert.priority,
                cooldown_sec=alert.cooldown_sec,
                category=alert.category,
                label=alert.text,
            )

        logger.warning("Cache para alerta '%s' (voz=%s) ausente e TTS nao configurado; alerta ignorado.", alert_id, active_voice or "none")
        return False

    def enqueue_wav(
        self,
        wav_path: Path,
        key: str | None = None,
        priority: AlertPriority = AlertPriority.NORMAL,
        cooldown_sec: float = 0.0,
        category: str = "wav",
        label: str | None = None,
    ) -> bool:
        item_key = key or wav_path.stem
        if not self._can_enqueue(item_key, priority, cooldown_sec, bypass_global_cooldown=(cooldown_sec <= 0.0)):
            return False
        with self._lock:
            gen = self._speech_gen
            self._queue.put(
                _QueuedAudio(
                    priority=int(priority),
                    seq=next(self._seq),
                    key=item_key,
                    category=category,
                    cooldown_sec=cooldown_sec,
                    kind="wav",
                    wav_path=wav_path,
                    text=label or item_key,
                    enqueued_gen=gen,
                )
            )
        return True

    def enqueue_pcm(
        self,
        pcm_bytes: bytes,
        key: str,
        priority: AlertPriority = AlertPriority.NORMAL,
        cooldown_sec: float = 0.0,
        category: str = "pcm",
        sample_rate: int | None = None,
        label: str | None = None,
    ) -> bool:
        if not self._can_enqueue(key, priority, cooldown_sec, bypass_global_cooldown=(cooldown_sec <= 0.0)):
            return False
        with self._lock:
            gen = self._speech_gen
            self._queue.put(
                _QueuedAudio(
                    priority=int(priority),
                    seq=next(self._seq),
                    key=key,
                    category=category,
                    cooldown_sec=cooldown_sec,
                    kind="pcm",
                    pcm_bytes=pcm_bytes,
                    sample_rate=sample_rate or self.sample_rate,
                    text=label or key,
                    enqueued_gen=gen,
                )
            )
        return True

    def enqueue_tts(
        self,
        text: str,
        key: str | None = None,
        priority: AlertPriority = AlertPriority.NORMAL,
        cooldown_sec: float = 0.0,
        category: str = "ai",
        on_audio_ready: Callable[[int], None] | None = None,
        max_age_sec: float | None = None,
    ) -> bool:
        item_key = key or f"tts:{hash(text)}"
        bypass = category == "ai" or cooldown_sec <= 0.0
        if not self._can_enqueue(item_key, priority, cooldown_sec, bypass_global_cooldown=bypass):
            return False
        with self._lock:
            gen = self._speech_gen
            self._queue.put(
                _QueuedAudio(
                    priority=int(priority),
                    seq=next(self._seq),
                    key=item_key,
                    category=category,
                    cooldown_sec=cooldown_sec,
                    kind="tts_stream",
                    text=text,
                    sample_rate=self.tts_client.sample_rate if self.tts_client else self.sample_rate,
                    on_audio_ready=on_audio_ready,
                    created_at=time.monotonic(),
                    max_age_sec=max_age_sec,
                    enqueued_gen=gen,
                )
            )
        return True

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            item = self._queue.get()
            if item is None or item.kind == "stop":
                self._queue.task_done()
                break

            if item.max_age_sec is not None and (time.monotonic() - item.created_at) > item.max_age_sec:
                with self._lock:
                    self._pending_keys.discard(item.key)
                self._queue.task_done()
                continue

            with self._lock:
                if item.priority != int(AlertPriority.CRITICAL) and item.enqueued_gen < self._speech_gen:
                    self._pending_keys.discard(item.key)
                    self._queue.task_done()
                    continue
                cancel_ev = threading.Event()
                self._active_cancel_event = cancel_ev
                self._current_text = item.text or ""
                self._is_speaking = True

            try:
                self._play_item(item, cancel_ev)
                now = time.monotonic()
                with self._lock:
                    self._last_played_by_key[item.key] = now
                    self._last_global_play = now
                    self._played_log.append((now, item.key, AlertPriority(item.priority)))
            except Exception as exc:  # pragma: no cover - runtime safety
                logger.exception("Erro ao reproduzir audio '%s': %s", item.key, exc)
            finally:
                with self._lock:
                    if self._active_cancel_event is cancel_ev:
                        self._active_cancel_event = None
                    self._current_text = ""
                    self._is_speaking = False
                    self._pending_keys.discard(item.key)
                self._output_rms = 0.0
                self._queue.task_done()

    def _play_item(self, item: _QueuedAudio, cancel_ev: threading.Event | None = None) -> None:
        if self._is_aborted(cancel_ev):
            return
        if self.on_play_callback is not None:
            self.on_play_callback(item.key, item.text or item.key)

        if self.dry_run:
            if item.on_audio_ready is not None:
                try:
                    item.on_audio_ready(0)
                except Exception:
                    pass
            if cancel_ev is not None:
                cancel_ev.wait(0.05)
            else:
                time.sleep(0.05)
            return

        if sd is None and winsound is None:
            raise RuntimeError("Nenhum backend de audio disponivel.")

        if item.kind == "wav" and item.wav_path is not None:
            if item.on_audio_ready is not None:
                try:
                    item.on_audio_ready(0)
                except Exception:
                    pass
            self._play_wav_file(item.wav_path, cancel_ev=cancel_ev)
        elif item.kind == "pcm" and item.pcm_bytes is not None:
            if item.on_audio_ready is not None:
                try:
                    item.on_audio_ready(0)
                except Exception:
                    pass
            self._play_pcm_bytes(item.pcm_bytes, item.sample_rate, cancel_ev=cancel_ev)
        elif item.kind == "tts_stream" and item.text is not None:
            if self.tts_client is None or not self.tts_client.is_configured:
                raise RuntimeError("TTSClient nao configurado.")
            t_tts0 = time.monotonic()
            chunk_iter = iter(self.tts_client.stream_pcm(item.text))
            first_chunk = next(chunk_iter, None)
            tts_ms = int(round((time.monotonic() - t_tts0) * 1000))
            if item.on_audio_ready is not None:
                try:
                    item.on_audio_ready(tts_ms)
                except Exception:
                    pass
            if not first_chunk or self._is_aborted(cancel_ev):
                return
            # Le sample_rate APOS o 1o chunk (Piper carrega a taxa real do .onnx.json no primeiro synthesize)
            effective_rate = int(getattr(self.tts_client, "sample_rate", item.sample_rate) or item.sample_rate)
            self._play_stream_overlapped(first_chunk, chunk_iter, effective_rate, cancel_ev=cancel_ev)

    @staticmethod
    def resolve_default_output_device() -> int | None:
        """Retorna o roteador dinamico do Windows (segue sempre o dispositivo atual do sistema)."""
        if sd is None:
            return None
        try:
            with PORTAUDIO_LOCK:
                hostapis = list(sd.query_hostapis())
                all_devs = list(sd.query_devices())
            # DirectSound 'Driver de som primario' acompanha trocas de dispositivo no Windows em tempo real.
            for api in hostapis:
                name = str(api.get("name", "")).lower()
                default_out = api.get("default_output_device", -1)
                if "directsound" in name and isinstance(default_out, int) and default_out >= 0:
                    return default_out
            for idx, dev in enumerate(all_devs):
                if dev.get("max_output_channels", 0) > 0:
                    dev_name = str(dev.get("name", "")).lower()
                    if "mapeador de som" in dev_name or "sound mapper" in dev_name:
                        return idx
        except Exception:
            return None
        return None

    def _effective_device(self) -> int | str | None:
        if self.output_device is not None:
            return self.output_device
        return self.resolve_default_output_device()

    @staticmethod
    def _resolve_playback_rate(device: int | str | None, source_rate: int, channels: int = 1) -> int:
        if sd is None:
            return source_rate
        with PORTAUDIO_LOCK:
            try:
                sd.check_output_settings(device=device, channels=channels, dtype="int16", samplerate=source_rate)
                return source_rate
            except Exception:
                dev_info = sd.query_devices(device, kind="output")
                return int(dev_info.get("default_samplerate", 48000))

    @staticmethod
    def _calc_rms(chunk: np.ndarray) -> float:
        if chunk.size == 0:
            return 0.0
        vals = chunk.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(vals * vals)))
        return min(1.0, rms * 3.2)

    def _apply_volume(self, audio: np.ndarray) -> np.ndarray:
        vol = self._volume
        if vol >= 0.999:
            return audio
        if vol <= 0.001:
            return np.zeros(0, dtype=np.int16)
        scaled = np.clip(audio.astype(np.float32) * vol, -32768.0, 32767.0)
        return scaled.astype(np.int16)

    def _play_winsound(
        self,
        audio: np.ndarray,
        sample_rate: int,
        channels: int,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        """Reproduz WAV em memoria via WinMM nativo (segue o dispositivo padrao do Windows sem conflitar com PortAudio)."""
        assert winsound is not None
        if audio.size == 0 or self._is_aborted(cancel_ev):
            return
        pcm = np.ascontiguousarray(audio, dtype=np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm.tobytes())

        done = threading.Event()
        win_samples = max(1, int(sample_rate * 0.05))
        flat = pcm[:, 0] if pcm.ndim > 1 else pcm

        def _env_worker() -> None:
            pos = 0
            n = len(flat)
            while not done.is_set() and not self._is_aborted(cancel_ev) and pos < n:
                end = min(n, pos + win_samples)
                self._output_rms = self._calc_rms(flat[pos:end])
                pos = end
                done.wait(0.05)
            self._output_rms = 0.0

        if self._is_aborted(cancel_ev):
            return
        env_thread = threading.Thread(target=_env_worker, name="WinSoundRMS", daemon=True)
        env_thread.start()
        try:
            if self._is_aborted(cancel_ev):
                return
            winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY)
        finally:
            done.set()
            env_thread.join(timeout=0.3)
            self._output_rms = 0.0

    @staticmethod
    def _is_directsound_device(device: int | str | None) -> bool:
        if sd is None:
            return False
        try:
            with PORTAUDIO_LOCK:
                info = sd.query_devices(device, kind="output")
                ha = sd.query_hostapis(info["hostapi"])
            return "directsound" in str(ha.get("name", "")).lower()
        except Exception:
            return False

    def _play_portaudio(
        self,
        audio: np.ndarray,
        sample_rate: int,
        channels: int,
        device: int | str | None,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        """Reproduz PCM em dispositivo especifico via PortAudio (MME/WASAPI bloqueante ou DirectSound serializado)."""
        assert sd is not None
        if audio.size == 0 or self._is_aborted(cancel_ev):
            return
        out_rate = self._resolve_playback_rate(device, sample_rate, channels=channels)
        resampled = self._resample_int16(audio, sample_rate, out_rate)
        if self._is_directsound_device(device):
            # PortAudio DirectSound nao bloqueia corretamente em Pa_WriteStream; usa play() serializado.
            if self._is_aborted(cancel_ev):
                return
            self._output_rms = self._calc_rms(resampled)
            self._directsound_active = True
            try:
                sd.play(resampled, samplerate=out_rate, device=device, blocking=True)
            finally:
                self._directsound_active = False
                self._output_rms = 0.0
            return

        frames = np.ascontiguousarray(resampled.reshape(-1, channels), dtype=np.int16)
        with PORTAUDIO_LOCK:
            stream = sd.OutputStream(
                samplerate=out_rate,
                channels=channels,
                dtype="int16",
                device=device,
                blocksize=1024,
            )
            stream.start()
        try:
            for start in range(0, len(frames), 1024):
                if self._is_aborted(cancel_ev):
                    break
                blk = frames[start : start + 1024]
                self._output_rms = self._calc_rms(blk)
                stream.write(blk)
        finally:
            self._output_rms = 0.0
            with PORTAUDIO_LOCK:
                try:
                    stream.stop()
                finally:
                    stream.close()

    def _play_audio_array(
        self,
        audio: np.ndarray,
        sample_rate: int,
        channels: int,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        if audio.size == 0 or self._is_aborted(cancel_ev):
            return
        if self._volume <= 0.001:
            self._output_rms = 0.0
            return
        scaled = self._apply_volume(audio)
        if scaled.size == 0:
            self._output_rms = 0.0
            return
        if self.output_device is None and winsound is not None:
            self._play_winsound(scaled, sample_rate=sample_rate, channels=channels, cancel_ev=cancel_ev)
            return
        device = self._effective_device()
        self._play_portaudio(scaled, sample_rate=sample_rate, channels=channels, device=device, cancel_ev=cancel_ev)

    @staticmethod
    def _resample_int16(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        if src_rate == dst_rate or audio.size == 0:
            return audio
        if audio.ndim == 1:
            n_out = max(1, int(round(len(audio) * dst_rate / src_rate)))
            x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
            x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
            return np.interp(x_new, x_old, audio.astype(np.float32)).astype(np.int16)
        n_out = max(1, int(round(audio.shape[0] * dst_rate / src_rate)))
        x_old = np.linspace(0.0, 1.0, audio.shape[0], endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        cols = [np.interp(x_new, x_old, audio[:, ch].astype(np.float32)) for ch in range(audio.shape[1])]
        return np.column_stack(cols).astype(np.int16)

    def _play_wav_file(self, wav_path: Path, cancel_ev: threading.Event | None = None) -> None:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            sampwidth = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())

        if sampwidth != 2:
            raise ValueError(f"Formato WAV nao suportado (sampwidth={sampwidth}, esperado 2 bytes/16-bit).")

        audio = np.frombuffer(frames, dtype=np.int16)
        if channels > 1:
            audio = audio.reshape(-1, channels)

        if self.radio_filter:
            audio = apply_radio_filter(audio, sample_rate=sample_rate, add_squelch=True)

        self._play_audio_array(audio, sample_rate=sample_rate, channels=channels, cancel_ev=cancel_ev)

    def _play_pcm_bytes(
        self,
        pcm_bytes: bytes,
        sample_rate: int,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        if not pcm_bytes or self._is_aborted(cancel_ev):
            return
        audio = np.frombuffer(pcm_bytes, dtype=np.int16)
        if self.radio_filter:
            audio = apply_radio_filter(audio, sample_rate=sample_rate, add_squelch=True)
        self._play_audio_array(audio, sample_rate=sample_rate, channels=1, cancel_ev=cancel_ev)

    def _play_stream_overlapped(
        self,
        first_chunk: bytes,
        chunk_iter: Iterator[bytes],
        sample_rate: int,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        """Toca a 1a frase imediatamente enquanto sintetiza as proximas em paralelo (squelch unico)."""
        chunk_q: queue.Queue[bytes | None] = queue.Queue()

        def _producer() -> None:
            try:
                for nxt in chunk_iter:
                    if self._is_aborted(cancel_ev):
                        break
                    if nxt:
                        chunk_q.put(nxt)
            except Exception as exc:
                logger.warning("Erro ao sintetizar proxima frase do TTS: %s", exc)
            finally:
                chunk_q.put(None)

        producer = threading.Thread(target=_producer, name="TTSPrefetch", daemon=True)
        producer.start()

        if self.radio_filter:
            first_arr = np.frombuffer(first_chunk, dtype=np.int16)
            filtered_first = apply_radio_filter(first_arr, sample_rate=sample_rate, add_squelch=False)
            gap = np.zeros(int(sample_rate * 0.02), dtype=np.int16)
            click_in = make_squelch_click(sample_rate, opening=True)
            self._play_audio_array(
                np.concatenate([click_in, gap, filtered_first]),
                sample_rate=sample_rate,
                channels=1,
                cancel_ev=cancel_ev,
            )
        else:
            self._play_audio_array(
                np.frombuffer(first_chunk, dtype=np.int16),
                sample_rate=sample_rate,
                channels=1,
                cancel_ev=cancel_ev,
            )

        while not self._is_aborted(cancel_ev):
            try:
                nxt = chunk_q.get(timeout=0.05)
            except queue.Empty:
                continue
            if nxt is None:
                break
            arr = np.frombuffer(nxt, dtype=np.int16)
            if self.radio_filter:
                arr = apply_radio_filter(arr, sample_rate=sample_rate, add_squelch=False)
            self._play_audio_array(arr, sample_rate=sample_rate, channels=1, cancel_ev=cancel_ev)

        if self.radio_filter and not self._is_aborted(cancel_ev):
            gap = np.zeros(int(sample_rate * 0.02), dtype=np.int16)
            click_out = make_squelch_click(sample_rate, opening=False)
            self._play_audio_array(
                np.concatenate([gap, click_out]),
                sample_rate=sample_rate,
                channels=1,
                cancel_ev=cancel_ev,
            )
        if not self._is_aborted(cancel_ev):
            producer.join(timeout=2.0)

    def _play_pcm_stream(
        self,
        chunks: Iterator[bytes],
        sample_rate: int,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        assert sd is not None
        device = self._effective_device()
        out_rate = self._resolve_playback_rate(device, sample_rate, channels=1)
        with sd.RawOutputStream(
            samplerate=out_rate,
            channels=1,
            dtype="int16",
            device=device,
        ) as stream:
            if self.radio_filter and not self._is_aborted(cancel_ev):
                click_in = make_squelch_click(sample_rate, opening=True)
                stream.write(self._resample_int16(click_in, sample_rate, out_rate).tobytes())

            remainder = b""
            for chunk in chunks:
                if self._is_aborted(cancel_ev):
                    break
                buf = remainder + chunk
                even_len = len(buf) - (len(buf) % 2)
                if even_len > 0:
                    pcm = np.frombuffer(buf[:even_len], dtype=np.int16)
                    if self.radio_filter:
                        pcm = apply_radio_filter(pcm, sample_rate=sample_rate, add_squelch=False)
                    if self._volume <= 0.001:
                        self._output_rms = 0.0
                        remainder = buf[even_len:]
                        continue
                    pcm = self._apply_volume(pcm)
                    if out_rate != sample_rate:
                        pcm = self._resample_int16(pcm, sample_rate, out_rate)
                    self._output_rms = self._calc_rms(pcm)
                    stream.write(pcm.tobytes())
                remainder = buf[even_len:]

            if self.radio_filter and not self._is_aborted(cancel_ev) and self._volume > 0.001:
                click_out = self._apply_volume(make_squelch_click(sample_rate, opening=False))
                stream.write(self._resample_int16(click_out, sample_rate, out_rate).tobytes())
            self._output_rms = 0.0
