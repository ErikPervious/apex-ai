from __future__ import annotations

import numpy as np


def _fft_bandpass(samples: np.ndarray, sample_rate: int, low_hz: float = 300.0, high_hz: float = 3400.0) -> np.ndarray:
    """Filtro passa-banda leve (300-3400 Hz) com rampa suave usando apenas numpy."""
    n = len(samples)
    if n < 32:
        return samples

    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    spec = np.fft.rfft(samples)

    # Transicao suave para evitar ringing metalico
    low_taper = np.clip((freqs - (low_hz * 0.6)) / (low_hz * 0.4), 0.0, 1.0)
    high_taper = np.clip(((high_hz * 1.15) - freqs) / (high_hz * 0.15), 0.0, 1.0)
    mask = low_taper * high_taper

    filtered = np.fft.irfft(spec * mask, n=n)
    return filtered.astype(np.float32)


def make_squelch_click(sample_rate: int = 24000, opening: bool = True) -> np.ndarray:
    """Gera um clique sutil de abertura/fechamento de radio (squelch) em int16."""
    duration = 0.055 if opening else 0.045
    n = max(16, int(sample_rate * duration))
    t = np.linspace(0.0, duration, n, endpoint=False)

    rng = np.random.default_rng(101 if opening else 202)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    noise = _fft_bandpass(noise, sample_rate, low_hz=700.0, high_hz=2900.0)

    tone_freq = 1250.0 if opening else 920.0
    tone = np.sin(2.0 * np.pi * tone_freq * t).astype(np.float32)
    env = np.hanning(n).astype(np.float32)

    mixed = (0.14 * noise + 0.08 * tone) * env
    return np.clip(mixed * 32767.0, -32767.0, 32767.0).astype(np.int16)


def apply_radio_filter(audio: np.ndarray, sample_rate: int = 24000, add_squelch: bool = True) -> np.ndarray:
    """Aplica efeito sutil de radio de equipe (passa-banda 300-3400 Hz + compressao leve + squelch)."""
    if audio.size == 0:
        return audio

    mono = audio[:, 0] if audio.ndim > 1 else audio
    f32 = mono.astype(np.float32) / 32768.0

    filtered = _fft_bandpass(f32, sample_rate, low_hz=300.0, high_hz=3400.0)

    driven = np.tanh(filtered * 1.45) * 0.92

    peak = float(np.max(np.abs(driven))) if driven.size else 0.0
    if peak > 1e-4:
        driven = driven * min(1.2, 0.88 / peak)

    out_i16 = np.clip(driven * 32767.0, -32767.0, 32767.0).astype(np.int16)

    if add_squelch:
        gap = np.zeros(int(sample_rate * 0.02), dtype=np.int16)
        start_click = make_squelch_click(sample_rate, opening=True)
        end_click = make_squelch_click(sample_rate, opening=False)
        out_i16 = np.concatenate([start_click, gap, out_i16, gap, end_click])

    if audio.ndim > 1:
        return np.column_stack([out_i16] * audio.shape[1])
    return out_i16
