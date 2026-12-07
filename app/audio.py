"""ffmpeg helpers: turn any audio/video file into fixed-length 16 kHz mono WAV chunks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class AudioError(RuntimeError):
    pass


def probe_duration(path: Path) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return float(json.loads(out)["format"]["duration"])
    except (subprocess.CalledProcessError, KeyError, ValueError) as e:
        raise AudioError(f"Could not read media duration (is this an audio/video file?): {e}") from e


def split_audio(src: Path, out_dir: Path, chunk_seconds: int) -> list[tuple[Path, float]]:
    """Extract the audio track and split it. Returns [(chunk_path, offset_seconds), ...]."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    cmd = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(src),
        "-vn", "-ac", "1", "-ar", "16000",
        "-f", "segment", "-segment_time", str(chunk_seconds), "-reset_timestamps", "1",
        "-c:a", "pcm_s16le",
        str(out_dir / "chunk_%05d.wav"),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg failed: {proc.stderr.strip()[-2000:]}")
    chunks = sorted(out_dir.glob("chunk_*.wav"))
    if not chunks:
        raise AudioError("No audio track found in the file.")
    # PCM segments cut on exact sample boundaries, so offsets are index * chunk length.
    return [(p, float(i * chunk_seconds)) for i, p in enumerate(chunks)]
