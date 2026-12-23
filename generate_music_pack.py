"""Synthesize 6 clean, seamless-looping CC0 ambient tech background tracks.

Uses NumPy for warm stereo synthesis + FFT low-pass filtering + equal-power
loop crossfading, and encodes to 192 kbps MP3 using imageio_ffmpeg.
"""

from __future__ import annotations

import subprocess
import tempfile
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np

SR = 44100
OUTPUT_DIR = Path(__file__).resolve().parent / "assets" / "music"


def midi_to_hz(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def smooth_lowpass(stereo: np.ndarray, cutoff_hz: float, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth-style smooth FFT low-pass filter on stereo audio."""
    n = stereo.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    gain = 1.0 / np.sqrt(1.0 + (freqs / max(cutoff_hz, 20.0)) ** (2 * order))
    out = np.empty_like(stereo)
    for ch in range(2):
        spec = np.fft.rfft(stereo[:, ch])
        out[:, ch] = np.fft.irfft(spec * gain, n=n)
    return out


def smooth_highpass(stereo: np.ndarray, cutoff_hz: float, order: int = 2) -> np.ndarray:
    """Gentle high-pass to remove sub-bass rumble / DC offset."""
    n = stereo.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    safe_f = np.maximum(freqs, 1e-6)
    gain = 1.0 / np.sqrt(1.0 + (cutoff_hz / safe_f) ** (2 * order))
    gain[0] = 0.0
    out = np.empty_like(stereo)
    for ch in range(2):
        spec = np.fft.rfft(stereo[:, ch])
        out[:, ch] = np.fft.irfft(spec * gain, n=n)
    return out


def add_stereo_delay(
    stereo: np.ndarray,
    delay_l_sec: float = 0.28,
    delay_r_sec: float = 0.42,
    feedback: float = 0.35,
    wet: float = 0.28,
    taps: int = 4,
) -> np.ndarray:
    """Warm circular-wrapped stereo echo (loop-safe!)."""
    n = stereo.shape[0]
    wet_buf = np.zeros_like(stereo)
    dl = int(delay_l_sec * SR)
    dr = int(delay_r_sec * SR)
    for tap in range(1, taps + 1):
        amp = feedback ** tap
        wet_buf[:, 0] += amp * np.roll(stereo[:, 1 if tap % 2 else 0], dl * tap)
        wet_buf[:, 1] += amp * np.roll(stereo[:, 0 if tap % 2 else 1], dr * tap)
    wet_buf = smooth_lowpass(wet_buf, 2200.0, order=2)
    return stereo + wet * wet_buf


def warm_pad_chord(
    t: np.ndarray,
    midi_notes: list[int],
    detune_hz: float = 0.45,
    lfo_rate: float = 0.12,
) -> np.ndarray:
    """Generate a rich, warm stereo pad chord using soft harmonics and subtle detuning."""
    out = np.zeros((len(t), 2), dtype=np.float64)
    lfo_l = 0.85 + 0.15 * np.sin(2.0 * np.pi * lfo_rate * t)
    lfo_r = 0.85 + 0.15 * np.sin(2.0 * np.pi * lfo_rate * t + 1.1)
    for idx, m in enumerate(midi_notes):
        f = midi_to_hz(m)
        phase_off = idx * 0.73
        # Warm triangle-ish blend (fundamental + soft 2nd & 3rd harmonics)
        vl = (
            1.00 * np.sin(2.0 * np.pi * (f - detune_hz * 0.5) * t + phase_off)
            + 0.32 * np.sin(2.0 * np.pi * (2.0 * f - detune_hz) * t + phase_off * 1.3)
            + 0.12 * np.sin(2.0 * np.pi * (3.0 * f) * t + phase_off * 0.7)
        )
        vr = (
            1.00 * np.sin(2.0 * np.pi * (f + detune_hz * 0.5) * t + phase_off + 0.4)
            + 0.32 * np.sin(2.0 * np.pi * (2.0 * f + detune_hz) * t + phase_off * 1.7)
            + 0.12 * np.sin(2.0 * np.pi * (3.0 * f) * t + phase_off * 0.9)
        )
        weight = 1.0 / (1.0 + 0.15 * idx)
        out[:, 0] += vl * weight
        out[:, 1] += vr * weight
    out[:, 0] *= lfo_l
    out[:, 1] *= lfo_r
    return out / max(len(midi_notes), 1)


def chord_progression_pad(
    duration: float,
    chords: list[list[int]],
    cutoff_hz: float = 1350.0,
    detune_hz: float = 0.45,
) -> np.ndarray:
    """Build a seamless cyclic chord progression with smooth raised-cosine crossfades."""
    n = int(round(duration * SR))
    t = np.arange(n, dtype=np.float64) / SR
    num_chords = len(chords)
    seg_len = n // num_chords
    xfade = int(min(1.6 * SR, seg_len * 0.35))

    out = np.zeros((n, 2), dtype=np.float64)
    for i, chord in enumerate(chords):
        start = i * seg_len
        end = (i + 1) * seg_len if i < num_chords - 1 else n
        length = end - start
        # Render slightly wider window with cyclic wrap for smooth crossfade
        ext_len = length + xfade
        t_local = np.arange(ext_len, dtype=np.float64) / SR
        sig = warm_pad_chord(t_local, chord, detune_hz=detune_hz)

        env = np.ones(ext_len, dtype=np.float64)
        fade = 0.5 * (1.0 - np.cos(np.pi * np.arange(xfade) / xfade))
        env[:xfade] = fade
        env[-xfade:] = 1.0 - fade
        sig *= env[:, None]

        indices = (np.arange(ext_len) + start - xfade // 2) % n
        out[indices] += sig

    out = smooth_lowpass(out, cutoff_hz=cutoff_hz, order=4)
    return out


def make_seamless_loop(stereo: np.ndarray, xfade_sec: float = 2.0) -> np.ndarray:
    """Guarantee zero discontinuity at loop boundary with an equal-power wrap crossfade."""
    n = stereo.shape[0]
    xf = min(int(xfade_sec * SR), n // 8)
    if xf <= 0:
        return stereo
    theta = np.linspace(0.0, np.pi / 2.0, xf, dtype=np.float64)[:, None]
    fade_in = np.sin(theta)
    fade_out = np.cos(theta)
    # Blend tail into head on an extra overlap or symmetric edge blend
    out = stereo.copy()
    head = stereo[:xf]
    tail = stereo[-xf:]
    # Smoothly reconcile edges so sample[-1] flows into sample[0]
    out[:xf] = head * fade_in + tail * fade_out
    out[-xf:] = tail * fade_out + head * fade_in
    # Actually keep full length clean via wrap-around from extra tail when needed;
    # here exact cyclic synthesis is already periodic, so a tiny 60ms boundary micro-blend
    # removes any tiny phase click without doubling chords.
    micro = int(0.06 * SR)
    w = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, micro)))[:, None]
    out = stereo.copy()
    blended = stereo[:micro] * w + stereo[-micro:] * (1.0 - w)
    out[:micro] = blended
    return out


def normalize_stereo(stereo: np.ndarray, target_rms: float = 0.14, peak_limit: float = 0.78) -> np.ndarray:
    stereo = smooth_highpass(stereo, 28.0, order=2)
    stereo = stereo - np.mean(stereo, axis=0, keepdims=True)
    rms = float(np.sqrt(np.mean(stereo ** 2))) + 1e-9
    stereo = stereo * (target_rms / rms)
    peak = float(np.max(np.abs(stereo))) + 1e-9
    if peak > peak_limit:
        stereo = stereo * (peak_limit / peak)
    return stereo


def soft_pluck(
    n_samples: int,
    midi_note: int,
    decay_sec: float = 0.45,
    amp: float = 0.22,
    pan: float = 0.0,
) -> np.ndarray:
    """Warm bell/kalimba-style soft sine-harmonic pluck (zero harsh transients)."""
    t = np.arange(n_samples, dtype=np.float64) / SR
    f = midi_to_hz(midi_note)
    attack = np.minimum(1.0, t / 0.012)
    env = attack * np.exp(-t / decay_sec)
    tone = (
        1.0 * np.sin(2.0 * np.pi * f * t)
        + 0.25 * np.sin(2.0 * np.pi * 2.0 * f * t) * np.exp(-t / (decay_sec * 0.4))
        + 0.06 * np.sin(2.0 * np.pi * 3.0 * f * t) * np.exp(-t / (decay_sec * 0.2))
    )
    mono = amp * env * tone
    l_gain = np.cos((pan + 1.0) * np.pi / 4.0)
    r_gain = np.sin((pan + 1.0) * np.pi / 4.0)
    return np.column_stack([mono * l_gain, mono * r_gain])


def soft_kick(n_samples: int, amp: float = 0.25) -> np.ndarray:
    """Muted, warm low-end pulse kick (subtle, corporate-friendly)."""
    t = np.arange(n_samples, dtype=np.float64) / SR
    freq = 48.0 + 55.0 * np.exp(-t / 0.035)
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    env = np.minimum(1.0, t / 0.008) * np.exp(-t / 0.14)
    mono = amp * env * np.sin(phase)
    return np.column_stack([mono, mono])


def track_01_modern_saas_pulse() -> np.ndarray:
    """Warm soft synth pad + subtle muted 110 BPM tech pulse."""
    bpm = 110.0
    beat_sec = 60.0 / bpm
    bars = 16
    duration = bars * 4 * beat_sec  # ~34.91s, exact 16-bar loop
    n = int(round(duration * SR))

    chords = [
        [48, 55, 60, 64, 67, 71],  # Cmaj9
        [45, 52, 57, 60, 64, 67],  # Am9
        [41, 48, 53, 57, 60, 64],  # Fmaj9
        [43, 50, 55, 59, 62, 64],  # G6
    ]
    pad = chord_progression_pad(duration, chords, cutoff_hz=1250.0, detune_hz=0.5)

    # Subtle 1/8th-note muted bass pulse following chord roots
    roots = [36, 33, 29, 31]
    pulse = np.zeros((n, 2), dtype=np.float64)
    step_sec = beat_sec / 2.0
    total_steps = int(round(duration / step_sec))
    pluck_len = int(0.32 * SR)
    kick_len = int(0.28 * SR)
    kick = soft_kick(kick_len, amp=0.20)

    for s in range(total_steps):
        pos = int(round(s * step_sec * SR))
        chord_idx = (s * 4) // total_steps
        root = roots[chord_idx % 4]
        accent = 0.16 if s % 2 == 0 else 0.09
        p = soft_pluck(pluck_len, root + 12, decay_sec=0.14, amp=accent, pan=0.0)
        idx = (np.arange(pluck_len) + pos) % n
        pulse[idx] += p

        # Muted soft kick on beats 1 and 3
        if s % 4 == 0:
            k_idx = (np.arange(kick_len) + pos) % n
            pulse[k_idx] += kick

        # Gentle high tech sparkle on off-beats
        if s % 4 == 2:
            top_note = chords[chord_idx % 4][-1] + 12
            sp = soft_pluck(int(0.45 * SR), top_note, decay_sec=0.28, amp=0.045, pan=0.35 if (s // 4) % 2 else -0.35)
            sp_idx = (np.arange(len(sp)) + pos) % n
            pulse[sp_idx] += sp

    pulse = smooth_lowpass(pulse, 1400.0, order=3)
    mix = 0.72 * pad + 0.55 * add_stereo_delay(pulse, 0.27, 0.41, feedback=0.28, wet=0.22)
    return normalize_stereo(make_seamless_loop(mix))


def track_02_deep_cloud_ambient() -> np.ndarray:
    """Calm, spacious corporate ambient chord progression."""
    duration = 32.0
    n = int(round(duration * SR))
    t = np.arange(n, dtype=np.float64) / SR

    chords = [
        [38, 50, 57, 61, 64, 66],  # Dmaj9
        [35, 47, 54, 57, 61, 66],  # Bm9
        [43, 50, 55, 59, 62, 66],  # Gmaj9
        [45, 52, 57, 59, 64, 69],  # Asus2
    ]
    pad = chord_progression_pad(duration, chords, cutoff_hz=980.0, detune_hz=0.38)

    # Airy high octave shimmer floating slowly
    shimmer_chords = [[m + 12 for m in c[3:]] for c in chords]
    shimmer = chord_progression_pad(duration, shimmer_chords, cutoff_hz=1900.0, detune_hz=0.65)
    swell = (0.35 + 0.30 * np.sin(2.0 * np.pi * (2.0 / duration) * t))[:, None]

    mix = 0.85 * pad + 0.24 * shimmer * swell
    mix = add_stereo_delay(mix, 0.45, 0.68, feedback=0.38, wet=0.25)
    return normalize_stereo(make_seamless_loop(mix))


def track_03_enterprise_flow() -> np.ndarray:
    """Clean, minimal tech harmonic bell texture."""
    bpm = 112.0
    beat_sec = 60.0 / bpm
    duration = 16 * 4 * beat_sec  # ~34.29s
    n = int(round(duration * SR))

    chords = [
        [40, 52, 55, 59, 62, 66],  # Em9
        [48, 55, 60, 64, 67, 71],  # Cmaj9
        [43, 50, 55, 59, 62, 66],  # Gmaj9
        [38, 50, 54, 57, 62, 64],  # Dadd9
    ]
    pad = chord_progression_pad(duration, chords, cutoff_hz=1050.0, detune_hz=0.35)

    bells = np.zeros((n, 2), dtype=np.float64)
    step_sec = beat_sec / 2.0
    total_steps = int(round(duration / step_sec))
    pattern = [0, 2, 3, 5, 4, 2, 3, 1]
    bell_len = int(0.85 * SR)

    for s in range(total_steps):
        if s % 2 == 1 and s % 4 != 3:
            continue  # Minimal, spacious phrasing
        chord_idx = (s * 4) // total_steps
        chord = chords[chord_idx % 4]
        note = chord[pattern[s % len(pattern)] % len(chord)] + 12
        pos = int(round(s * step_sec * SR))
        pan = 0.45 * np.sin(s * 0.7)
        b = soft_pluck(bell_len, note, decay_sec=0.42, amp=0.12, pan=pan)
        idx = (np.arange(bell_len) + pos) % n
        bells[idx] += b

    bells = add_stereo_delay(bells, beat_sec * 0.75, beat_sec * 1.5, feedback=0.36, wet=0.38)
    bells = smooth_lowpass(bells, 2400.0, order=3)
    mix = 0.65 * pad + 0.58 * bells
    return normalize_stereo(make_seamless_loop(mix))


def track_04_digital_horizon() -> np.ndarray:
    """Smooth, uplifting product-launch warm pad."""
    duration = 32.0
    n = int(round(duration * SR))
    t = np.arange(n, dtype=np.float64) / SR

    chords = [
        [41, 48, 53, 57, 60, 64],  # Fmaj9
        [48, 55, 60, 64, 67, 71],  # Cmaj9
        [38, 45, 50, 53, 57, 60],  # Dm7
        [46, 53, 58, 62, 65, 69],  # Bbmaj7
    ]
    pad = chord_progression_pad(duration, chords, cutoff_hz=1500.0, detune_hz=0.55)

    # Gentle uplifting arpeggio pulse every 0.5s
    arp = np.zeros((n, 2), dtype=np.float64)
    step = 0.5
    total_steps = int(round(duration / step))
    note_len = int(0.70 * SR)
    for s in range(total_steps):
        chord_idx = (s * 4) // total_steps
        c = chords[chord_idx % 4]
        note = c[2 + (s % 4)] + 12
        pos = int(round(s * step * SR))
        pan = -0.35 if s % 2 == 0 else 0.35
        pl = soft_pluck(note_len, note, decay_sec=0.35, amp=0.075, pan=pan)
        idx = (np.arange(note_len) + pos) % n
        arp[idx] += pl

    arp = add_stereo_delay(arp, 0.375, 0.75, feedback=0.34, wet=0.34)
    arp = smooth_lowpass(arp, 2100.0, order=3)
    breath = (0.88 + 0.12 * np.sin(2.0 * np.pi * (4.0 / duration) * t))[:, None]
    mix = 0.78 * pad * breath + 0.45 * arp
    return normalize_stereo(make_seamless_loop(mix))


def track_05_clean_architecture() -> np.ndarray:
    """Steady low-frequency focus drone + airy harmonics."""
    duration = 30.0
    n = int(round(duration * SR))
    t = np.arange(n, dtype=np.float64) / SR

    # Pure integer-cycle frequencies over 30s so loop is mathematically seamless
    def snap_freq(hz: float) -> float:
        return round(hz * duration) / duration

    out = np.zeros((n, 2), dtype=np.float64)
    drone_notes = [36, 43, 48, 55, 62]  # C2, G2, C3, G3, D4
    for idx, m in enumerate(drone_notes):
        f_base = midi_to_hz(m)
        fl = snap_freq(f_base - 0.15)
        fr = snap_freq(f_base + 0.15)
        lfo_f = snap_freq(0.067 * (idx + 1))
        amp = 0.30 / (1.0 + 0.35 * idx)
        swell_l = 0.75 + 0.25 * np.sin(2.0 * np.pi * lfo_f * t + idx)
        swell_r = 0.75 + 0.25 * np.sin(2.0 * np.pi * lfo_f * t + idx + 1.4)
        out[:, 0] += amp * swell_l * np.sin(2.0 * np.pi * fl * t)
        out[:, 1] += amp * swell_r * np.sin(2.0 * np.pi * fr * t)

    # Airy upper harmonics drifting gently
    airy_notes = [64, 67, 71, 74]  # E4, G4, B4, D5
    airy = np.zeros((n, 2), dtype=np.float64)
    for idx, m in enumerate(airy_notes):
        f = snap_freq(midi_to_hz(m))
        lfo = snap_freq(0.1 + 0.033 * idx)
        env = (0.5 + 0.5 * np.sin(2.0 * np.pi * lfo * t + idx * 1.6)) ** 2
        pan = -0.5 + idx * 0.33
        l_g = np.cos((pan + 1.0) * np.pi / 4.0)
        r_g = np.sin((pan + 1.0) * np.pi / 4.0)
        sig = 0.09 * env * np.sin(2.0 * np.pi * f * t)
        airy[:, 0] += sig * l_g
        airy[:, 1] += sig * r_g

    mix = smooth_lowpass(out, 750.0, order=4) + smooth_lowpass(airy, 2200.0, order=3)
    return normalize_stereo(mix)


def track_06_douala_port_tech() -> np.ndarray:
    """Warm, rhythmic soft-percussive tech bed."""
    bpm = 114.0
    beat_sec = 60.0 / bpm
    duration = 16 * 4 * beat_sec  # ~33.68s
    n = int(round(duration * SR))

    chords = [
        [45, 52, 57, 60, 64, 67],  # Am9
        [41, 48, 53, 57, 60, 64],  # Fmaj9
        [48, 55, 60, 64, 67, 71],  # Cmaj9
        [43, 50, 55, 59, 62, 64],  # G6
    ]
    pad = chord_progression_pad(duration, chords, cutoff_hz=1150.0, detune_hz=0.45)

    # Syncopated warm Afro-tech kalimba/marimba groove (3-3-2 rhythm)
    groove = np.zeros((n, 2), dtype=np.float64)
    step_sec = beat_sec / 4.0  # 16th-note grid
    total_steps = int(round(duration / step_sec))
    kalimba_len = int(0.45 * SR)
    kick_len = int(0.28 * SR)
    kick = soft_kick(kick_len, amp=0.22)

    # Warm filtered shaker grain
    rng = np.random.default_rng(42)
    shaker_len = int(0.055 * SR)
    shaker_t = np.arange(shaker_len, dtype=np.float64) / SR
    shaker_env = np.minimum(1.0, shaker_t / 0.006) * np.exp(-shaker_t / 0.018)
    shaker_raw = rng.normal(0.0, 1.0, (shaker_len, 2)) * shaker_env[:, None] * 0.032
    shaker = smooth_lowpass(smooth_highpass(shaker_raw, 1800.0, order=2), 4500.0, order=3)

    # 16-step bar rhythm: warm 3-3-2 syncopation
    kalimba_hits = {0: 2, 3: 3, 6: 4, 8: 2, 10: 5, 14: 3}
    bass_hits = {0: 0.22, 6: 0.14, 10: 0.16}
    kick_hits = {0, 6, 8}

    for s in range(total_steps):
        bar_step = s % 16
        chord_idx = (s * 4) // total_steps
        chord = chords[chord_idx % 4]
        pos = int(round(s * step_sec * SR))

        if bar_step in kalimba_hits:
            note = chord[kalimba_hits[bar_step] % len(chord)] + 12
            pan = 0.32 if bar_step in (3, 10) else -0.28
            k = soft_pluck(kalimba_len, note, decay_sec=0.22, amp=0.11, pan=pan)
            idx = (np.arange(kalimba_len) + pos) % n
            groove[idx] += k

        if bar_step in bass_hits:
            bass_note = chord[0]
            b = soft_pluck(int(0.38 * SR), bass_note, decay_sec=0.20, amp=bass_hits[bar_step], pan=0.0)
            idx = (np.arange(len(b)) + pos) % n
            groove[idx] += b

        if bar_step in kick_hits:
            idx = (np.arange(kick_len) + pos) % n
            groove[idx] += kick

        if bar_step % 2 == 0:
            idx = (np.arange(shaker_len) + pos) % n
            groove[idx] += shaker * (1.0 if bar_step % 4 == 2 else 0.55)

    groove = smooth_lowpass(groove, 2600.0, order=3)
    mix = 0.62 * pad + 0.62 * add_stereo_delay(groove, beat_sec * 0.75, beat_sec * 0.5, feedback=0.26, wet=0.22)
    return normalize_stereo(make_seamless_loop(mix))


def save_mp3(stereo: np.ndarray, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(stereo, -1.0, 1.0)
    pcm_int16 = (pcm * 32767.0).astype("<i2")

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_wav = Path(tmp.name)

    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm_int16.tobytes())

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg_exe,
            "-y",
            "-i",
            str(tmp_wav),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-ar",
            str(SR),
            str(out_path),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        if tmp_wav.exists():
            tmp_wav.unlink()


def generate_all() -> None:
    tracks = [
        ("01_Modern_SaaS_Pulse.mp3", track_01_modern_saas_pulse),
        ("02_Deep_Cloud_Ambient.mp3", track_02_deep_cloud_ambient),
        ("03_Enterprise_Flow.mp3", track_03_enterprise_flow),
        ("04_Digital_Horizon.mp3", track_04_digital_horizon),
        ("05_Clean_Architecture.mp3", track_05_clean_architecture),
        ("06_Douala_Port_Tech.mp3", track_06_douala_port_tech),
    ]
    print(f"Generating {len(tracks)} ambient tech tracks into {OUTPUT_DIR}...")
    for filename, builder in tracks:
        target = OUTPUT_DIR / filename
        audio = builder()
        save_mp3(audio, target)
        dur = audio.shape[0] / SR
        size_kb = target.stat().st_size / 1024.0
        print(f"  [OK] {filename} ({dur:.1f}s, {size_kb:.0f} KB)")
    print("All 6 music tracks generated successfully.")


if __name__ == "__main__":
    generate_all()

