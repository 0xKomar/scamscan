"""Audio features of a video: Chromaprint fingerprint and voice-over / music segment keys.

Deepfake scam videos reuse one synthetic voice-over (or one music bed) under different
visuals. The mono 11 025 Hz track (decoded by ffmpeg into a pipe, at most MAX_SECONDS)
is fingerprinted with Chromaprint (``fpcalc -raw``: ~8.08 32-bit values per second,
classical chroma filters, no learned model):

* ``fp``: the raw fingerprint, kept for pairwise checks. ``match`` slides one fingerprint
  over the other and returns the longest aligned run with a low bit-error rate, so a
  15 s clip inside a 60 s video is found; unrelated audio sits near 0.5, the same
  synthetic voice reading another text near 0.3.
* ``keys``: the engine feature ``audio_segment`` (a set family). Re-encoded copies of
  the same audio keep many fingerprint values bit-exact, while different audio, even the
  same voice reading a different script, shares almost none. A clip cut at an arbitrary
  point is misaligned against the 1365-sample hop, so the values are computed at four
  sample offsets and pooled; then a clip finds 60-85 % of its values in the source.

Silent and near-silent frames (RMS below SILENCE_DBFS) give no keys and are masked out
of ``match``; a file without an audio track, or with only silence, is reported silent.
"""

from __future__ import annotations

import base64
import json
import subprocess
import zlib

import numpy as np

SR = 11025
MAX_SECONDS = 600
SILENCE_DBFS = -45.0  # frame RMS below this is silence
MIN_VOICED_SECONDS = 2.0  # less voiced audio than this counts as silent
HOP, WIN = 1365, 4096  # Chromaprint (algorithm 2) frame hop and length in samples
SHIFTS = (0, 341, 682, 1023)  # sample offsets the keys are computed at (quarter hops)
KEY_KEEP = 2  # keep 1 in KEY_KEEP keys (chosen by hash, the same on every file)
MAX_KEYS = 6000
MATCH_MIN_SECONDS = 6.0  # aligned run (BER < 0.25) that counts as the same audio
CP_STEP = HOP / SR  # seconds per Chromaprint value


# ---------------------------------------------------------------- decoding


def has_audio_stream(path: str) -> bool:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "json", path],
        capture_output=True,
        timeout=120,
    )
    return bool(json.loads(r.stdout or b"{}").get("streams"))


def decode(path: str, seconds: int = MAX_SECONDS) -> np.ndarray:
    """Mono 11 025 Hz samples as int16 (empty when there is no audio)."""
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            path,
            "-vn",
            "-sn",
            "-dn",
            "-map",
            "0:a:0?",
            "-t",
            str(seconds),
            "-ac",
            "1",
            "-ar",
            str(SR),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        timeout=900,
    )
    return np.frombuffer(r.stdout, dtype="<i2")


def chromaprint(pcm: np.ndarray) -> np.ndarray:
    """Raw Chromaprint values of the samples (fpcalc reads the PCM from stdin)."""
    if len(pcm) < SR * 3:
        return np.zeros(0, np.uint32)
    r = subprocess.run(
        [
            "fpcalc",
            "-format",
            "s16le",
            "-rate",
            str(SR),
            "-channels",
            "1",
            "-raw",
            "-json",
            "-length",
            str(MAX_SECONDS),
            "-",
        ],
        input=pcm.tobytes(),
        capture_output=True,
        timeout=300,
    )
    if r.returncode != 0:
        raise RuntimeError(f"fpcalc: {r.stderr.decode(errors='replace')[:200]}")
    return np.array(json.loads(r.stdout).get("fingerprint") or [], dtype=np.int64).astype(np.uint32)


def frame_db(pcm: np.ndarray) -> np.ndarray:
    """RMS level (dBFS) of each Chromaprint frame (WIN samples every HOP)."""
    n = max(0, 1 + (len(pcm) - WIN) // HOP)
    if not n:
        return np.zeros(0, np.float32)
    sq = np.concatenate([[0.0], np.cumsum((pcm.astype(np.float64) / 32768.0) ** 2)])
    starts = HOP * np.arange(n)
    return 10 * np.log10((sq[starts + WIN] - sq[starts]) / WIN + 1e-12)


# ---------------------------------------------------------------- segment keys


def segment_keys(pcm: np.ndarray, fp0: np.ndarray | None = None) -> list[str]:
    """Chromaprint values of the voiced audio, taken at SHIFTS sample offsets so that a clip cut
    anywhere still lands on the same values; held notes (a value repeated by its neighbour) are
    dropped and the rest sampled by hash (1 in KEY_KEEP)."""
    keys = set()
    for shift in SHIFTS:
        part = pcm[shift:]
        fp = fp0 if shift == 0 and fp0 is not None else chromaprint(part)
        voiced = voiced_mask(part, len(fp))
        for i, v in enumerate(fp.tolist()):
            if not voiced[i] or (i and fp[i - 1] == v) or (i + 1 < len(fp) and fp[i + 1] == v):
                continue
            if ((v * 0x9E3779B1) & 0xFFFFFFFF) % KEY_KEEP == 0:
                keys.add(f"{v:08x}")
    return sorted(keys)[:MAX_KEYS]


# ---------------------------------------------------------------- partial Chromaprint match


def popcount32(x: np.ndarray) -> np.ndarray:
    return np.bitwise_count(x.astype(np.uint32))


def voiced_mask(pcm: np.ndarray, n: int) -> np.ndarray:
    """Per Chromaprint value: True when the audio under it is not silent."""
    db = frame_db(pcm)
    m = np.zeros(n, bool)
    k = min(n, len(db))
    m[:k] = db[:k] > SILENCE_DBFS
    return m


def _longest_run(good: np.ndarray) -> tuple[int, int]:
    """(length, start) of the longest run of True values."""
    edges = np.diff(np.concatenate([[0], good.astype(np.int8), [0]]))
    starts, ends = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
    if not len(starts):
        return 0, 0
    k = int(np.argmax(ends - starts))
    return int(ends[k] - starts[k]), int(starts[k])


def match(
    a: np.ndarray,
    b: np.ndarray,
    ma: np.ndarray | None = None,
    mb: np.ndarray | None = None,
    max_ber: float = 0.25,
    win: int = 16,
    min_frames: int = 24,
) -> dict:
    """Longest aligned common segment of two raw fingerprints over all offsets.

    A frame counts as matching when the bit-error rate averaged over ``win`` values
    (~2 s) around it is below ``max_ber`` and both frames are voiced. Returns the offset
    (seconds of b's start inside a), the length of the longest matching run (seconds)
    and its mean bit-error rate. On synthetic re-encoded clips (15-30 s, other bitrate,
    codec, volume, a music bed mixed in) the run covers the clip at BER 0.10-0.20, while
    the same synthetic voice reading another script gives runs of at most ~3.5 s;
    ``matched`` is set from MATCH_MIN_SECONDS."""
    a, b = np.asarray(a, np.uint32), np.asarray(b, np.uint32)
    ma = np.ones(len(a), bool) if ma is None else np.asarray(ma, bool)
    mb = np.ones(len(b), bool) if mb is None else np.asarray(mb, bool)
    best = dict(offset_s=0.0, seconds=0.0, ber=0.5)
    if min(len(a), len(b)) < min_frames:
        return dict(best, matched=False)
    kernel = np.ones(win, np.float32) / win
    best_len = 0
    for off in range(-(len(b) - min_frames), len(a) - min_frames + 1):
        i0, j0 = max(0, off), max(0, -off)
        n = min(len(a) - i0, len(b) - j0)
        if n < max(min_frames, best_len + 1):
            continue
        bits = popcount32(a[i0 : i0 + n] ^ b[j0 : j0 + n]).astype(np.float32) / 32.0
        smooth = np.convolve(bits, kernel, mode="same")
        good = (smooth < max_ber) & ma[i0 : i0 + n] & mb[j0 : j0 + n]
        if good.sum() <= best_len:
            continue
        run, start = _longest_run(good)
        if run > best_len:
            best_len = run
            best = dict(
                offset_s=round(off * CP_STEP, 2),
                seconds=round(run * CP_STEP, 2),
                ber=round(float(bits[start : start + run].mean()), 3),
            )
    best["matched"] = best["seconds"] >= MATCH_MIN_SECONDS
    return best


def _b64(raw: bytes) -> str:
    return base64.b64encode(zlib.compress(raw, 9)).decode()


def encode_fp(fp: np.ndarray) -> str:
    return _b64(np.asarray(fp, "<u4").tobytes())


def decode_fp(s: str) -> np.ndarray:
    return np.frombuffer(zlib.decompress(base64.b64decode(s)), "<u4") if s else np.zeros(0, np.uint32)


# ---------------------------------------------------------------- analysis and record features


def analyse(path: str) -> dict:
    """Uncached audio analysis of one media file."""
    if not has_audio_stream(path):
        return dict(track=False, silent=True, seconds=0.0, voiced_seconds=0.0, fp="", fp_mask="", keys=[])
    pcm = decode(path)
    db = frame_db(pcm)
    voiced = float((db > SILENCE_DBFS).sum() * HOP / SR)
    silent = voiced < MIN_VOICED_SECONDS
    fp = np.zeros(0, np.uint32) if silent else chromaprint(pcm)
    mask = voiced_mask(pcm, len(fp))
    return dict(
        track=True,
        silent=silent,
        seconds=round(len(pcm) / SR, 2),
        voiced_seconds=round(voiced, 2),
        fp=encode_fp(fp) if len(fp) else "",
        fp_mask=_b64(np.packbits(mask).tobytes()) if len(fp) else "",
        keys=[] if silent else segment_keys(pcm, fp),
    )


def fingerprint(res: dict) -> tuple[np.ndarray, np.ndarray]:
    """(fingerprint, voiced mask) of a cached analysis, ready for ``match``."""
    fp = decode_fp(res.get("fp", ""))
    raw = zlib.decompress(base64.b64decode(res["fp_mask"])) if res.get("fp_mask") else b""
    mask = np.unpackbits(np.frombuffer(raw, np.uint8))[: len(fp)].astype(bool)
    return fp, mask if len(mask) == len(fp) else np.ones(len(fp), bool)


def apply(rec, res: dict, rel: str) -> dict:
    """Features of one analysed track: ``audio_segment`` keys, or ``audio_silent`` = 1."""
    if res["silent"]:
        rec.add("audio_silent", 1)
    for k in res["keys"]:
        rec.add("audio_segment", k)
    if res.get("fp"):
        rec.info.setdefault("audio_fingerprints", []).append(dict(source=rel, fp=res["fp"], fp_mask=res["fp_mask"]))
    return dict(
        audio_track=res["track"],
        audio_silent=res["silent"],
        audio_voiced_s=res["voiced_seconds"],
        audio_keys=len(res["keys"]),
    )
