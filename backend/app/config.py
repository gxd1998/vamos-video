import os
from pathlib import Path
from dataclasses import dataclass


@dataclass(frozen=True)
class LibraryDef:
    key: str
    folder: str
    label: str
    kind: str  # "movie" | "series" | "clip"
    is_private: bool = False


MEDIA_ROOT = Path(os.getenv("CINEMA_MEDIA_ROOT", "/data/jellyfin/media"))
DATA_DIR = Path(os.getenv("CINEMA_DATA_DIR", "/data/vamos-cinema/data"))
WEB_DIR = Path(os.getenv("CINEMA_WEB_DIR", "/data/vamos-cinema/web"))
DB_PATH = DATA_DIR / "cinema.db"
THUMBS_DIR = DATA_DIR / "thumbs"
COVERS_DIR = DATA_DIR / "covers"
COMIC_COVERS_DIR = DATA_DIR / "comic_covers"
SUBS_CACHE_DIR = DATA_DIR / "subs_cache"

# Online Anime (AnimeFlow-compatible) settings
ANIME_CACHE_DIR = Path(os.getenv("CINEMA_ANIME_CACHE_DIR", "/data/vamos-cinema/AnimeFlow"))
ANIME_COVERS_DIR = DATA_DIR / "anime_covers"
CLASH_PROXY_URL = os.getenv("CINEMA_CLASH_PROXY", "http://127.0.0.1:7890")
ANIME_AUTO_CACHE_INTERVAL_SEC = int(os.getenv("CINEMA_ANIME_AUTO_CACHE_SEC", "7200"))
ANIME_CACHE_MAX_GB = max(10, int(os.getenv("CINEMA_ANIME_CACHE_MAX_GB", "100")))
ANIME_CACHE_TARGET_GB = max(5, min(ANIME_CACHE_MAX_GB - 5, int(os.getenv("CINEMA_ANIME_CACHE_TARGET_GB", "90"))))
ANIME_CACHE_MAX_BYTES = ANIME_CACHE_MAX_GB * 1024 * 1024 * 1024
ANIME_CACHE_TARGET_BYTES = ANIME_CACHE_TARGET_GB * 1024 * 1024 * 1024

# Comic library directories: (path, label, is_private)
COMIC_ROOTS: list[tuple[Path, str, bool]] = [
    (Path(os.getenv("CINEMA_COMICS_PUBLIC", "/data/comics")), "漫画", False),
    (Path(os.getenv("CINEMA_COMICS_PRIVATE", "/data/18comic")), "私密漫画", True),
]
COMIC_ARCHIVE_EXTS = {".zip", ".cbz"}
COMIC_AUTO_SCAN_INTERVAL_SEC = int(os.getenv("CINEMA_COMIC_AUTO_SCAN_SEC", "3600"))

DEFAULT_PIN = os.getenv("CINEMA_DEFAULT_PIN", "1234")
ADMIN_INIT_USER = os.getenv("CINEMA_ADMIN_USER", "admin")
ADMIN_INIT_PASSWORD = os.getenv("CINEMA_ADMIN_PASSWORD", "")
HOST = os.getenv("CINEMA_HOST", "0.0.0.0")
PORT = int(os.getenv("CINEMA_PORT", "8095"))

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".ts", ".wmv", ".webm", ".m4v", ".flv"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

# Explicit mapping for the 4 directories in /data/jellyfin/media.
# Any extra top-level folders added in the future are auto-discovered as public "other".
LIBRARIES: list[LibraryDef] = [
    LibraryDef(key="movie", folder="moives", label="电影", kind="movie", is_private=False),
    LibraryDef(key="anime", folder="animation", label="番剧", kind="series", is_private=False),
    LibraryDef(key="fc2", folder="fc2", label="FC2", kind="clip", is_private=True),
    LibraryDef(key="jaav", folder="jaav", label="JAAV", kind="clip", is_private=True),
]

LIB_BY_FOLDER = {lib.folder.lower(): lib for lib in LIBRARIES}
LIB_BY_KEY = {lib.key: lib for lib in LIBRARIES}
