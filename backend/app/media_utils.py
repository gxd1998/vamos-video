import hashlib
import logging
import mimetypes
import os
import re
import subprocess
from pathlib import Path
from typing import AsyncIterator, Optional

from .config import SUBS_CACHE_DIR

logger = logging.getLogger("vamos.cinema.media")

_vaapi_available: Optional[bool] = None
_nvenc_available: Optional[bool] = None


def check_nvenc_available() -> bool:
    global _nvenc_available
    if _nvenc_available is not None:
        return _nvenc_available
    try:
        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
                "-vf", "format=yuv420p",
                "-c:v", "h264_nvenc", "-preset", "p4", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        _nvenc_available = res.returncode == 0
    except Exception:
        _nvenc_available = False
    logger.info("NVIDIA NVENC hardware transcoding available: %s", _nvenc_available)
    return _nvenc_available


def check_vaapi_available() -> bool:
    global _vaapi_available
    if _vaapi_available is not None:
        return _vaapi_available
    render = Path("/dev/dri/renderD128")
    if not render.exists() or not os.access(render, os.R_OK | os.W_OK):
        _vaapi_available = False
        return False
    try:
        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-vaapi_device", "/dev/dri/renderD128",
                "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1",
                "-vf", "format=nv12,hwupload",
                "-c:v", "h264_vaapi", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=8,
            check=False,
        )
        _vaapi_available = res.returncode == 0
    except Exception:
        _vaapi_available = False
    logger.info("Intel VAAPI hardware transcoding available: %s", _vaapi_available)
    return _vaapi_available


def get_hw_accel_mode() -> str:
    if check_nvenc_available():
        return "nvenc"
    if check_vaapi_available():
        return "vaapi"
    return "software"


def guess_video_mime(path: Path) -> str:
    ext = path.suffix.lower()
    mapping = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
        ".avi": "video/x-msvideo",
        ".wmv": "video/x-ms-wmv",
        ".ts": "video/mp2t",
    }
    return mapping.get(ext) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def _decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "shift_jis", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def srt_to_vtt(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.startswith("WEBVTT"):
        return text + "\n"
    # Replace comma decimal separator in SRT timestamps: 00:01:23,456 -> 00:01:23.456
    converted = re.sub(
        r"(\d{1,2}:\d{2}:\d{2}),(\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}),(\d{3})",
        r"\1.\2 --> \3.\4",
        text,
    )
    # Strip ASS override tags if embedded in SRT
    converted = re.sub(r"\{\\[^}]+\}", "", converted)
    return "WEBVTT\n\n" + converted + "\n"


def _parse_vtt_time(ts: str) -> float:
    parts = ts.strip().split(":")
    if len(parts) == 3:
        h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
        return h * 3600 + m * 60 + s
    if len(parts) == 2:
        m, s = int(parts[0]), float(parts[1])
        return m * 60 + s
    return 0.0


def _fmt_vtt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def shift_vtt_timestamps(vtt_text: str, offset_sec: float) -> str:
    if offset_sec <= 0.01:
        return vtt_text
    lines = vtt_text.replace("\r\n", "\n").split("\n")
    out: list[str] = ["WEBVTT", ""]
    ts_re = re.compile(r"^((?:\d{1,2}:)?\d{2}:\d{2}\.\d{3})\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}\.\d{3})(.*)$")
    i = 0
    while i < len(lines):
        m = ts_re.match(lines[i].strip())
        if m:
            start_t = _parse_vtt_time(m.group(1)) - offset_sec
            end_t = _parse_vtt_time(m.group(2)) - offset_sec
            rest = m.group(3)
            i += 1
            cue_lines = []
            while i < len(lines) and lines[i].strip() != "":
                cue_lines.append(lines[i])
                i += 1
            if end_t > 0.05 and cue_lines:
                out.append(f"{_fmt_vtt_time(max(0.0, start_t))} --> {_fmt_vtt_time(end_t)}{rest}")
                out.extend(cue_lines)
                out.append("")
        else:
            i += 1
    return "\n".join(out) + "\n"


def convert_external_subtitle_to_vtt(sub_path: Path) -> str:
    ext = sub_path.suffix.lower()
    if ext == ".vtt":
        return _decode_text_bytes(sub_path.read_bytes())
    if ext == ".srt":
        return srt_to_vtt(_decode_text_bytes(sub_path.read_bytes()))
    # .ass / .ssa -> use ffmpeg for clean WebVTT conversion
    SUBS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = hashlib.md5(f"{sub_path}:{sub_path.stat().st_mtime}".encode("utf-8")).hexdigest()
    out_vtt = SUBS_CACHE_DIR / f"ext_{cache_key}.vtt"
    if not out_vtt.exists():
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(sub_path), "-f", "webvtt", str(out_vtt)],
            capture_output=True,
            timeout=20,
            check=False,
        )
    if out_vtt.exists():
        return out_vtt.read_text(encoding="utf-8", errors="replace")
    return "WEBVTT\n\n"


def extract_internal_subtitle_to_vtt(video_path: Path, stream_index: int) -> str:
    SUBS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = hashlib.md5(f"{video_path}:{video_path.stat().st_size}:{stream_index}".encode("utf-8")).hexdigest()
    out_vtt = SUBS_CACHE_DIR / f"int_{cache_key}.vtt"
    if out_vtt.exists() and out_vtt.stat().st_size > 12:
        return out_vtt.read_text(encoding="utf-8", errors="replace")

    res = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(video_path),
            "-map", f"0:{stream_index}",
            "-f", "webvtt",
            str(out_vtt),
        ],
        capture_output=True,
        timeout=45,
        check=False,
    )
    if res.returncode == 0 and out_vtt.exists():
        return out_vtt.read_text(encoding="utf-8", errors="replace")
    return "WEBVTT\n\n"


QUALITY_PROFILES: dict[str, dict[str, int | str]] = {
    "1080p": {"height": 1080, "qp": 24, "crf": 23, "cq": 23, "bv": "3500k", "maxrate": "4500k", "bufsize": "9000k", "abitrate": "160k"},
    "720p": {"height": 720, "qp": 28, "crf": 25, "cq": 26, "bv": "1400k", "maxrate": "1800k", "bufsize": "3000k", "abitrate": "128k"},
    "480p": {"height": 480, "qp": 30, "crf": 26, "cq": 28, "bv": "700k", "maxrate": "950k", "bufsize": "1800k", "abitrate": "96k"},
    "360p": {"height": 360, "qp": 32, "crf": 28, "cq": 30, "bv": "400k", "maxrate": "550k", "bufsize": "1000k", "abitrate": "64k"},
}


def build_web_stream_cmd(
    video_path: Path,
    start_sec: float,
    web_remux: bool,
    audio_stream_index: Optional[int],
    burn_sub_stream_index: Optional[int],
    quality: str = "original",
) -> list[str]:
    """
    Build an ffmpeg command producing a seek-ready fragmented MP4 stream on stdout.
    Priority:
      1. Pure remux (-c copy) when quality=='original', H.264 + AAC, and no subtitle burn-in.
      2. NVIDIA NVENC (NVDEC + h264_nvenc with strict VBR + maxrate cap).
      3. Intel VAAPI (h264_vaapi CQP) fallback.
      4. Software libx264 fallback.
    """
    start = max(0.0, start_sec)
    q = (quality or "original").lower()
    force_transcode = q in QUALITY_PROFILES
    prof = QUALITY_PROFILES.get(q, QUALITY_PROFILES["1080p"])
    max_height = int(prof["height"])
    qp = int(prof["qp"])
    crf = int(prof["crf"])
    cq = int(prof["cq"])
    bv = str(prof["bv"])
    maxrate = str(prof["maxrate"])
    bufsize = str(prof["bufsize"])
    abitrate = str(prof["abitrate"])

    audio_map = f"0:{audio_stream_index}" if audio_stream_index is not None else "0:a:0?"

    if not force_transcode and web_remux and burn_sub_stream_index is None:
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
        if start > 0:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += [
            "-i", str(video_path),
            "-map", "0:v:0",
            "-map", audio_map,
            "-c:v", "copy",
            "-c:a", "copy",
            "-sn", "-dn",
            "-f", "mp4",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "pipe:1",
        ]
        return cmd

    use_nvenc = check_nvenc_available()
    use_vaapi = (not use_nvenc) and check_vaapi_available() and burn_sub_stream_index is None

    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    if use_nvenc:
        cmd += ["-hwaccel", "cuda"]
    elif use_vaapi:
        cmd += ["-vaapi_device", "/dev/dri/renderD128"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(video_path)]

    if burn_sub_stream_index is not None:
        cmd += [
            "-filter_complex",
            f"[0:v:0]scale=-2:'min({max_height},ih)'[v];[0:{burn_sub_stream_index}]scale=-2:'min({max_height},ih)'[s];[v][s]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass,format=yuv420p[out]",
            "-map", "[out]",
            "-map", audio_map,
        ]
        if use_nvenc:
            cmd += [
                "-c:v", "h264_nvenc",
                "-preset", "p4",
                "-rc", "vbr",
                "-cq", str(cq),
                "-b:v", bv,
                "-maxrate", maxrate,
                "-bufsize", bufsize,
                "-profile:v", "high",
            ]
        else:
            cmd += [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", str(crf),
                "-maxrate", maxrate,
                "-bufsize", bufsize,
                "-profile:v", "high",
                "-level", "4.1",
            ]
    elif use_nvenc:
        cmd += [
            "-map", "0:v:0",
            "-map", audio_map,
            "-vf", f"scale=-2:'min({max_height},ih)',format=yuv420p",
            "-c:v", "h264_nvenc",
            "-preset", "p4",
            "-rc", "vbr",
            "-cq", str(cq),
            "-b:v", bv,
            "-maxrate", maxrate,
            "-bufsize", bufsize,
            "-profile:v", "high",
        ]
    elif use_vaapi:
        cmd += [
            "-map", "0:v:0",
            "-map", audio_map,
            "-vf", f"scale=-2:'min({max_height},ih)',format=nv12,hwupload",
            "-c:v", "h264_vaapi",
            "-qp", str(qp),
        ]
    else:
        cmd += [
            "-map", "0:v:0",
            "-map", audio_map,
            "-vf", f"scale=-2:'min({max_height},ih)',format=yuv420p",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", str(crf),
            "-maxrate", maxrate,
            "-bufsize", bufsize,
            "-profile:v", "high",
            "-level", "4.1",
        ]

    cmd += [
        "-c:a", "aac",
        "-ac", "2",
        "-b:a", abitrate,
        "-sn", "-dn",
        "-f", "mp4",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "pipe:1",
    ]
    return cmd


async def iter_file_range(
    path: Path,
    start: int,
    end: int,
    request: object = None,
    chunk_size: int = 256 * 1024,
) -> AsyncIterator[bytes]:
    """
    Non-blocking, disconnect-safe file range streamer.
    - Offloads blocking disk I/O to worker threads so the asyncio loop never stalls.
    - Serializes read/close with a Lock and shields close in `finally` with
      anyio.CancelScope(shield=True) so task cancellation on client disconnect
      never leaks fds and never raises 'close() called during concurrent operation'.
    """
    import asyncio
    import threading
    import anyio

    io_lock = threading.Lock()
    closed = False
    f = await asyncio.to_thread(path.open, "rb")

    def _seek(pos: int) -> None:
        with io_lock:
            if not closed:
                f.seek(pos)

    def _read(n: int) -> bytes:
        with io_lock:
            if closed:
                return b""
            return f.read(n)

    def _close() -> None:
        nonlocal closed
        with io_lock:
            if not closed:
                closed = True
                try:
                    f.close()
                except Exception:
                    pass

    try:
        if start > 0:
            await asyncio.to_thread(_seek, start)
        remaining = end - start + 1
        while remaining > 0:
            if request is not None and await request.is_disconnected():  # type: ignore[attr-defined]
                break
            data = await asyncio.to_thread(_read, min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data
    finally:
        with anyio.CancelScope(shield=True):
            await asyncio.to_thread(_close)
