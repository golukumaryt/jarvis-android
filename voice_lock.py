# Voice Lock for J.A.R.V.I.S. Android — v3.0, 2026-12-07
# ---------------------------------------------------------------------------
# Owner-only voice lock + anti-recording liveness.
#
# What this does, honestly:
#   * VOICEPRINT (speaker check). On first run the owner records
#     "Hey Jarvis" 10 times in the app. From each recording we extract
#     a small feature vector (pitch statistics, spectral shape, energy
#     profile — see extract_features). The 10 vectors are stored ONLY
#     on the phone, in the app-private voiceprint.json. Nothing about
#     the voice ever leaves the phone. At wake-up / unlock, a fresh
#     recording is compared against the stored voiceprint; other
#     voices are refused with "I only answer to my owner".
#   * This is a BEST-EFFORT speaker check, not biometric-grade
#     security. It reliably blocks a different person speaking, and
#     it blocks a recording of a DIFFERENT person. It can NOT block a
#     good recording of the OWNER's own voice saying the same phrase
#     — no on-device check can, because the recording contains the
#     owner's real voice features. That is what the challenge is for.
#   * LIVENESS CHALLENGE (anti-recording). Before sensitive actions
#     (calls, texts, opening apps) and after the phone has been idle,
#     Jarvis speaks a RANDOM word/number and the user must repeat it.
#     A fixed recording cannot answer a random challenge it has never
#     heard. This is the real anti-recording gate.
#   * PLAYBACK-ARTIFACT HEURISTIC (best effort). Loudspeaker playback
#     usually loses high-frequency energy and sounds "flatter" than a
#     live voice close to the mic. We measure that and flag it. It is
#     NEVER the sole gate — it only triggers an extra challenge — and
#     it is labelled best-effort in the app, because room acoustics
#     vary and a good speaker can defeat it.
#
# What this does NOT do:
#   * It does not claim 100% spoof-proofing. No phone app can
#     guarantee that against a perfect recording on a good speaker.
#   * It does not do voice cloning and it does not copy the actor's
#     voice. Jarvis's spoken voice is the phone's own en-GB male TTS.
#
# Dependencies: Python standard library only (math, json, hashlib,
# secrets, random, struct, threading, time, os). On Android, raw
# audio capture uses android.media.AudioRecord via pyjnius. Off
# Android the capture functions report unavailable, but feature
# extraction and matching still work — so the module can be unit
# tested on a desktop with synthetic audio (see __main__ self-test).

import hashlib
import json
import math
import os
import random
import secrets
import struct
import threading
import time

try:
    from jnius import autoclass
    _HAVE_JNIUS = True
except Exception:
    _HAVE_JNIUS = False

SAMPLE_RATE = 16000
FRAME_LEN = 400        # 25 ms at 16 kHz
FRAME_HOP = 160        # 10 ms
FFT_SIZE = 256
ENROLL_COUNT = 10
ENROLL_PHRASE = "Hey Jarvis"

# Distance thresholds for the voiceprint match. The match score is
# the RMS z-score (root-mean-square of the per-dimension z-scores),
# so a genuine sample from the owner scores around 1.0 no matter how
# many dimensions the vector has, and a different voice scores
# several times higher. (A plain Euclidean distance would grow with
# sqrt(dimensions) — ~3.9 for a 15-dim vector even for the owner —
# which is why the first version's threshold of 2.0 rejected the
# owner. The metric was fixed to RMS z-score in v3.0.)
THRESHOLDS = {"strict": 1.15, "balanced": 1.35, "relaxed": 1.7}

# Words / numbers Jarvis can pick at random for the liveness challenge.
CHALLENGE_WORDS = [
    "apple", "river", "seven", "orange", "tiger", "silver", "lucky",
    "purple", "candle", "rocket", "banana", "guitar", "eleven",
    "midnight", "copper", "falcon", "meadow", "pepper", "sunset",
    "velvet",
]
CHALLENGE_NUMBERS = [
    "thirteen", "twenty four", "thirty seven", "forty two",
    "fifty nine", "sixty three", "seventy eight", "eighty one",
    "ninety five", "one hundred",
]
_NUMBER_WORDS = {
    "thirteen": "13", "twenty four": "24", "thirty seven": "37",
    "forty two": "42", "fifty nine": "59", "sixty three": "63",
    "seventy eight": "78", "eighty one": "81", "ninety five": "95",
    "one hundred": "100", "seven": "7", "eleven": "11",
}

VOICEPRINT_FILE = "voiceprint.json"


# ------------------------------------------------------------------ FFT
# Small radix-2 FFT in pure Python (stdlib only). 256 points, ~150
# frames per 2.5 s utterance: fast enough on a phone for a check that
# runs once per unlock, not continuously.

def _fft(a):
    n = len(a)
    if n == 1:
        return a
    even = _fft(a[0::2])
    odd = _fft(a[1::2])
    out = [0j] * n
    for k in range(n // 2):
        t = complex(math.cos(-2 * math.pi * k / n),
                    math.sin(-2 * math.pi * k / n)) * odd[k]
        out[k] = even[k] + t
        out[k + n // 2] = even[k] - t
    return out


# ------------------------------------------------------- feature extraction

def _autocorr_pitch(frame, sample_rate=SAMPLE_RATE):
    """Fundamental frequency by autocorrelation. Returns Hz, or 0.0
    when the frame is unvoiced / too quiet."""
    n = len(frame)
    if n < 80:
        return 0.0
    energy = sum(x * x for x in frame) / n
    if energy < 1e-5:  # silence
        return 0.0
    mean = sum(frame) / n
    x = [v - mean for v in frame]
    # Autocorrelation for lags 40..400 (40–400 Hz at 16 kHz).
    best_lag = 0
    best_val = 0.0
    c0 = sum(v * v for v in x) or 1.0
    for lag in range(40, min(400, n - 1)):
        c = sum(x[i] * x[i + lag] for i in range(n - lag)) / c0
        if c > best_val:
            best_val = c
            best_lag = lag
    # Voiced speech has a strong periodic peak; weak peak = unvoiced.
    if best_val < 0.35 or best_lag == 0:
        return 0.0
    return sample_rate / float(best_lag)


def _frame_features(frame):
    """Per-frame: rms, zero-crossing rate, pitch, spectral centroid,
    8-band log-energy profile, high-frequency ratio, spectral flatness."""
    n = len(frame)
    rms = math.sqrt(sum(x * x for x in frame) / max(1, n))
    zcr = 0
    for i in range(1, n):
        if (frame[i - 1] >= 0) != (frame[i] >= 0):
            zcr += 1
    zcr = zcr / float(n)
    pitch = _autocorr_pitch(frame)
    # Window + FFT (256 points, zero-padded / truncated).
    win = [frame[i] * (0.54 - 0.46 * math.cos(2 * math.pi * i / (n - 1)))
           for i in range(min(n, FFT_SIZE))]
    win += [0.0] * (FFT_SIZE - len(win))
    spec = _fft([complex(v, 0) for v in win])
    mags = [abs(spec[k]) for k in range(FFT_SIZE // 2)]  # 0..8 kHz
    total = sum(mags) + 1e-9
    centroid = sum(k * mags[k] for k in range(len(mags))) / total
    centroid_hz = centroid * (SAMPLE_RATE / float(FFT_SIZE))
    # 8 bands, 0..8 kHz, log energy, normalised to sum 1.
    bands = []
    band_w = len(mags) // 8
    for b in range(8):
        e = sum(mags[b * band_w:(b + 1) * band_w]) + 1e-9
        bands.append(math.log(e))
    bsum = sum(bands)
    bands = [b / bsum for b in bands] if bsum else [0.125] * 8
    # High-frequency ratio (6–8 kHz) and spectral flatness.
    hf = sum(mags[96:]) / total
    geo = math.exp(sum(math.log(m + 1e-9) for m in mags) / len(mags))
    flatness = geo / (total / len(mags))
    return {
        "rms": rms, "zcr": zcr, "pitch": pitch,
        "centroid": centroid_hz, "bands": bands,
        "hf_ratio": hf, "flatness": flatness,
    }


def pcm_to_samples(pcm_bytes):
    """16-bit little-endian PCM bytes -> list of floats in [-1, 1]."""
    count = len(pcm_bytes) // 2
    if count <= 0:
        return []
    vals = struct.unpack("<%dh" % count, pcm_bytes[:count * 2])
    return [v / 32768.0 for v in vals]


def extract_features(pcm_bytes):
    """PCM16 mono 16 kHz bytes -> 15-number voice feature vector.

    Returns (vector, diagnostics) or (None, reason) when the audio is
    too short / too quiet to use.
    Vector layout: [f0_median, f0_mean, f0_std, f0_range, zcr_mean,
    centroid_mean, rms_mean, voiced_ratio, band0..band7] — bands are
    the 8 log-energy profile values. Diagnostics carry the
    playback-artifact heuristic (hf_ratio, flatness)."""
    samples = pcm_to_samples(pcm_bytes)
    if len(samples) < SAMPLE_RATE // 2:  # need at least 0.5 s
        return None, "too short — please speak for a full second"
    frames = []
    for start in range(0, len(samples) - FRAME_LEN + 1, FRAME_HOP):
        frames.append(_frame_features(samples[start:start + FRAME_LEN]))
    if not frames:
        return None, "too short — please speak for a full second"
    voiced = [f for f in frames if f["pitch"] > 0]
    if len(voiced) < 5:
        return None, "too quiet or unclear — please speak closer to the phone"
    pitches = sorted(f["pitch"] for f in voiced)
    mid = len(pitches) // 2
    f0_med = pitches[mid]
    f0_mean = sum(pitches) / len(pitches)
    f0_std = math.sqrt(sum((p - f0_mean) ** 2 for p in pitches) / len(pitches))
    f0_range = pitches[-1] - pitches[0]
    zcr_mean = sum(f["zcr"] for f in frames) / len(frames)
    cent_mean = sum(f["centroid"] for f in frames) / len(frames)
    rms_mean = sum(f["rms"] for f in frames) / len(frames)
    voiced_ratio = len(voiced) / float(len(frames))
    bands = [sum(f["bands"][b] for f in frames) / len(frames)
             for b in range(8)]
    vector = [f0_med, f0_mean, f0_std, f0_range, zcr_mean, cent_mean,
              rms_mean, voiced_ratio] + bands
    diag = {
        "hf_ratio": sum(f["hf_ratio"] for f in frames) / len(frames),
        "flatness": sum(f["flatness"] for f in frames) / len(frames),
        "frames": len(frames), "voiced_frames": len(voiced),
        "f0_median": f0_med,
    }
    return vector, diag


def playback_flag(diag):
    """Best-effort playback heuristic. Returns (flagged, reason).

    Live speech close to the mic keeps clear high-frequency energy;
    loudspeaker playback usually loses it and sounds spectrally
    flatter. Thresholds are deliberately loose — this NEVER blocks
    on its own, it only asks Jarvis to run the random challenge.
    Labelled best-effort in the app for that reason."""
    if not diag:
        return False, ""
    hf = diag.get("hf_ratio", 0.5)
    flat = diag.get("flatness", 0.0)
    if hf < 0.06 and flat > 0.45:
        return True, ("the audio sounds like it may be coming from a "
                      "speaker, not a live voice")
    return False, ""


# ------------------------------------------------------------- voiceprint

def _mean_std(vectors):
    dim = len(vectors[0])
    mean = [sum(v[i] for v in vectors) / len(vectors) for i in range(dim)]
    std = []
    for i in range(dim):
        var = sum((v[i] - mean[i]) ** 2 for v in vectors) / len(vectors)
        s = math.sqrt(var)
        # Scale floor: a dimension whose enrolled samples barely vary
        # (e.g. a steady synthetic tone, or a band that is always
        # ~0.125) must not get a near-zero std — a near-zero std turns
        # a 1 Hz pitch wobble into a thousand-sigma "different
        # person". Floor each std at 8% of that dimension's mean, so
        # the match tolerates normal human variation between takes.
        floor = 0.08 * abs(mean[i]) if mean[i] else 0.01
        std.append(max(s, floor, 1e-3))
    return mean, std


def match_distance(vector, mean, std):
    """RMS z-score between a fresh vector and the enrolled
    voiceprint. Lower = more like the owner. A genuine sample scores
    ~1.0; a different voice typically scores 3–5x higher."""
    if len(vector) != len(mean):
        return 99.0
    n = len(vector)
    return math.sqrt(sum(((vector[i] - mean[i]) / std[i]) ** 2
                         for i in range(n)) / n)


class VoiceLock:
    """Owner voiceprint + PIN backup, stored only on this phone."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, VOICEPRINT_FILE)
        self.enrolled = False
        self.mean = None
        self.std = None
        self.samples = []
        self.threshold_name = "balanced"
        self.pin_salt = None
        self.pin_hash = None
        self.load()

    # -- persistence ------------------------------------------------
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not data.get("enrolled"):
                return
            self.samples = data.get("samples", [])
            if len(self.samples) < 3:
                return
            self.mean, self.std = _mean_std(self.samples)
            self.threshold_name = data.get("threshold", "balanced")
            self.pin_salt = data.get("pin_salt")
            self.pin_hash = data.get("pin_hash")
            self.enrolled = True
        except Exception:
            self.enrolled = False

    def save(self):
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({
                    "enrolled": self.enrolled,
                    "samples": self.samples,
                    "threshold": self.threshold_name,
                    "pin_salt": self.pin_salt,
                    "pin_hash": self.pin_hash,
                }, f)
            return True
        except Exception:
            return False

    @property
    def threshold(self):
        return THRESHOLDS.get(self.threshold_name, 2.0)

    def status_text(self):
        if not self.enrolled:
            return "Voice Lock: NOT TRAINED — anyone can wake Jarvis"
        return ("Voice Lock: ON — trained on your voice "
                "(%d samples, %s)" % (len(self.samples),
                                       self.threshold_name))

    # -- enrollment -------------------------------------------------
    def enroll_sample(self, pcm_bytes):
        """Add one 'Hey Jarvis' recording. Returns (ok, message)."""
        vector, diag = extract_features(pcm_bytes)
        if vector is None:
            return False, diag  # diag is the reason string here
        self.samples.append(vector)
        return True, ("Sample %d of %d recorded."
                      % (len(self.samples), ENROLL_COUNT))

    def finish_enrollment(self):
        """Call after ENROLL_COUNT samples. Returns (ok, message)."""
        if len(self.samples) < 3:
            return False, "Need at least 3 samples — please record more."
        self.samples = self.samples[:ENROLL_COUNT]
        self.mean, self.std = _mean_std(self.samples)
        self.enrolled = True
        self.save()
        return True, "Voice Lock is on, sir. Only your voice wakes me now."

    def reset(self):
        self.enrolled = False
        self.samples = []
        self.mean = None
        self.std = None
        self.pin_salt = None
        self.pin_hash = None
        try:
            if os.path.exists(self.path):
                os.remove(self.path)
        except Exception:
            pass

    # -- verification -----------------------------------------------
    def verify(self, pcm_bytes):
        """Check a fresh recording against the voiceprint.

        Returns (accepted, distance, diagnostics-dict). When not
        enrolled, everything is accepted (lock is off)."""
        if not self.enrolled:
            return True, 0.0, {"lock": "off"}
        vector, diag = extract_features(pcm_bytes)
        if vector is None:
            return False, 99.0, {"error": diag}
        dist = match_distance(vector, self.mean, self.std)
        diag = dict(diag) if isinstance(diag, dict) else {}
        diag["distance"] = dist
        diag["threshold"] = self.threshold
        flagged, reason = playback_flag(diag)
        diag["playback_flagged"] = flagged
        diag["playback_reason"] = reason
        return dist <= self.threshold, dist, diag

    # -- PIN backup ---------------------------------------------------
    def set_pin(self, pin):
        """Store a 4–8 digit PIN (salted hash only, never the PIN)."""
        pin = (pin or "").strip()
        if not pin.isdigit() or not (4 <= len(pin) <= 8):
            return False, "PIN must be 4 to 8 digits."
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"),
                                     salt.encode("utf-8"), 50000).hex()
        self.pin_salt, self.pin_hash = salt, digest
        if self.enrolled:
            self.save()
        return True, "Backup PIN saved."

    def check_pin(self, pin):
        if not self.pin_hash or not self.pin_salt:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", (pin or "").strip().encode("utf-8"),
            self.pin_salt.encode("utf-8"), 50000).hex()
        return secrets.compare_digest(digest, self.pin_hash)

    @property
    def has_pin(self):
        return bool(self.pin_hash)


# ------------------------------------------------------------- challenge

def new_challenge():
    """A random challenge word/number for the liveness check.
    Returns (spoken_text, [acceptable answers])."""
    if random.random() < 0.5:
        word = random.choice(CHALLENGE_WORDS)
        return word, [word]
    num = random.choice(CHALLENGE_NUMBERS)
    answers = [num]
    if num in _NUMBER_WORDS:
        answers.append(_NUMBER_WORDS[num])
    return num, answers


def challenge_passed(spoken_text, answers):
    """True when the transcript contains the challenge answer."""
    heard = (spoken_text or "").lower().strip()
    return any(a.lower() in heard for a in answers)


# ------------------------------------------------------- raw audio capture
# Android AudioRecord via pyjnius. Runs on a worker thread so the UI
# never freezes. Off-Android: reports unavailable.

def record_available():
    return _HAVE_JNIUS


def record_seconds(seconds=2.5, timeout=8.0):
    """Record raw PCM16 mono 16 kHz for `seconds`.

    Returns (pcm_bytes_or_None, error_or_None). Blocks the calling
    thread — call it from a worker thread, never the UI thread."""
    if not _HAVE_JNIUS:
        return None, "audio capture needs your Android phone"
    try:
        AudioRecord = autoclass("android.media.AudioRecord")
        MediaRecorder = autoclass("android.media.MediaRecorder")
        AudioFormat = autoclass("android.media.AudioFormat")
        min_buf = AudioRecord.getMinBufferSize(
            SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT)
        if min_buf <= 0:
            min_buf = SAMPLE_RATE * 2
        rec = AudioRecord(
            MediaRecorder.AudioSource.MIC, SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, max(min_buf, SAMPLE_RATE * 2))
        if rec.getState() != AudioRecord.STATE_INITIALIZED:
            return None, "microphone could not be opened"
        rec.startRecording()
        deadline = time.time() + timeout
        chunks = []
        got = 0
        want = int(SAMPLE_RATE * seconds) * 2
        while got < want and time.time() < deadline:
            buf = bytearray(4096)
            n = rec.read(buf, 0, len(buf))
            if n > 0:
                chunks.append(bytes(buf[:n]))
                got += n
            elif n < 0:
                break
            else:
                time.sleep(0.02)
        try:
            rec.stop()
        except Exception:
            pass
        try:
            rec.release()
        except Exception:
            pass
        data = b"".join(chunks)
        if len(data) < SAMPLE_RATE // 2:
            return None, "I heard almost nothing — please speak closer"
        return data, None
    except Exception as exc:
        return None, "microphone error: %s" % exc


def record_async(seconds, callback):
    """record_seconds on a worker thread; callback(pcm, error)."""
    def _run():
        pcm, err = record_seconds(seconds)
        try:
            callback(pcm, err)
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


# ---------------------------------------------------------------- self-test
# python3 voice_lock.py — synthesises two fake "voices" (different
# pitch + harmonics) and checks same-voice matches / other-voice
# refuses, plus PIN + challenge behaviour. No phone needed.

if __name__ == "__main__":
    import sys

    def synth(f0, seconds=2.0, seed=0):
        rnd = random.Random(seed)
        out = bytearray()
        for i in range(int(SAMPLE_RATE * seconds)):
            t = i / SAMPLE_RATE
            v = (0.5 * math.sin(2 * math.pi * f0 * t)
                 + 0.3 * math.sin(2 * math.pi * 2 * f0 * t)
                 + 0.15 * math.sin(2 * math.pi * 3 * f0 * t))
            v *= 0.6 + 0.4 * math.sin(2 * math.pi * 3 * t)
            v += rnd.uniform(-0.03, 0.03)
            out += struct.pack("<h", max(-32767, min(32767, int(v * 20000))))
        return bytes(out)

    tmp = "/tmp/jarvis_voicelock_test"
    os.makedirs(tmp, exist_ok=True)
    lock = VoiceLock(tmp)
    for i in range(10):
        ok, msg = lock.enroll_sample(synth(120, seed=i))
        assert ok, msg
    ok, msg = lock.finish_enrollment()
    assert ok, msg
    good, dist, _ = lock.verify(synth(122, seed=99))
    bad, dist2, _ = lock.verify(synth(210, seed=99))
    print("owner distance: %.2f (threshold %.1f) -> %s"
          % (dist, lock.threshold, "ACCEPT" if good else "REJECT"))
    print("other voice distance: %.2f -> %s"
          % (dist2, "ACCEPT" if bad else "REJECT"))
    ok, _ = lock.set_pin("2468")
    assert ok and lock.check_pin("2468") and not lock.check_pin("0000")
    word, answers = new_challenge()
    assert challenge_passed("I said " + word, answers)
    assert not challenge_passed("hello there", answers)
    print("PIN + challenge OK; voiceprint file:",
          os.path.exists(os.path.join(tmp, VOICEPRINT_FILE)))
    if good and not bad:
        print("SELF-TEST PASSED")
    else:
        print("SELF-TEST FAILED")
        sys.exit(1)
