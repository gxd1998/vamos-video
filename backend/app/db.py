import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .config import COMIC_COVERS_DIR, COVERS_DIR, DATA_DIR, DB_PATH, SUBS_CACHE_DIR, THUMBS_DIR


def ensure_dirs() -> None:
    for d in (DATA_DIR, THUMBS_DIR, COVERS_DIR, COMIC_COVERS_DIR, SUBS_CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def get_conn() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS media_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_key TEXT UNIQUE NOT NULL,
                library_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                is_private INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL,
                original_title TEXT NOT NULL DEFAULT '',
                year INTEGER,
                overview TEXT NOT NULL DEFAULT '',
                rating REAL,
                folder_rel TEXT NOT NULL,
                cover_path TEXT NOT NULL DEFAULT '',
                backdrop_path TEXT NOT NULL DEFAULT '',
                cover_aspect TEXT NOT NULL DEFAULT 'poster',
                is_manual_meta INTEGER NOT NULL DEFAULT 0,
                tmdb_id INTEGER,
                file_count INTEGER NOT NULL DEFAULT 0,
                total_duration REAL NOT NULL DEFAULT 0,
                added_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS media_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                rel_path TEXT UNIQUE NOT NULL,
                file_name TEXT NOT NULL,
                episode_title TEXT NOT NULL,
                season_num INTEGER NOT NULL DEFAULT 1,
                episode_num INTEGER NOT NULL DEFAULT 1,
                file_size INTEGER NOT NULL DEFAULT 0,
                mtime INTEGER NOT NULL DEFAULT 0,
                duration REAL NOT NULL DEFAULT 0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                video_codec TEXT NOT NULL DEFAULT '',
                video_profile TEXT NOT NULL DEFAULT '',
                audio_codec TEXT NOT NULL DEFAULT '',
                container TEXT NOT NULL DEFAULT '',
                web_direct INTEGER NOT NULL DEFAULT 0,
                web_remux INTEGER NOT NULL DEFAULT 0,
                streams_json TEXT NOT NULL DEFAULT '{}',
                ext_subs_json TEXT NOT NULL DEFAULT '[]',
                thumb_path TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS play_progress (
                file_id INTEGER PRIMARY KEY REFERENCES media_files(id) ON DELETE CASCADE,
                item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                position_sec REAL NOT NULL DEFAULT 0,
                duration_sec REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                audio_index INTEGER,
                subtitle_key TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS comics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comic_key TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                source_type TEXT NOT NULL,
                abs_path TEXT NOT NULL,
                is_private INTEGER NOT NULL DEFAULT 0,
                bucket_type TEXT NOT NULL DEFAULT '',
                bucket_key TEXT NOT NULL DEFAULT '',
                rank_order INTEGER DEFAULT NULL,
                chapter_count INTEGER NOT NULL DEFAULT 1,
                page_count INTEGER NOT NULL DEFAULT 0,
                file_size INTEGER NOT NULL DEFAULT 0,
                mtime INTEGER NOT NULL DEFAULT 0,
                cover_path TEXT NOT NULL DEFAULT '',
                pages_json TEXT NOT NULL DEFAULT '[]',
                added_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS comic_chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                chapter_key TEXT UNIQUE NOT NULL,
                chapter_index INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL,
                source_type TEXT NOT NULL,
                abs_path TEXT NOT NULL,
                page_count INTEGER NOT NULL DEFAULT 0,
                file_size INTEGER NOT NULL DEFAULT 0,
                mtime INTEGER NOT NULL DEFAULT 0,
                cover_path TEXT NOT NULL DEFAULT '',
                pages_json TEXT NOT NULL DEFAULT '[]',
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS comic_rankings (
                bucket_type TEXT NOT NULL,
                bucket_key TEXT NOT NULL,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                rank_order INTEGER DEFAULT NULL,
                PRIMARY KEY (bucket_type, bucket_key, comic_id)
            );

            CREATE TABLE IF NOT EXISTS comic_progress (
                comic_id INTEGER PRIMARY KEY REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS comic_chapter_progress (
                chapter_id INTEGER PRIMARY KEY REFERENCES comic_chapters(id) ON DELETE CASCADE,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_items_lib ON media_items(library_key, is_private);
            CREATE INDEX IF NOT EXISTS idx_files_item ON media_files(item_id, season_num, episode_num);
            CREATE INDEX IF NOT EXISTS idx_progress_updated ON play_progress(updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_comics_private ON comics(is_private, added_at DESC);
            CREATE INDEX IF NOT EXISTS idx_comic_rankings_bucket ON comic_rankings(bucket_type, bucket_key, rank_order);
            CREATE INDEX IF NOT EXISTS idx_comic_chapters_comic ON comic_chapters(comic_id, chapter_index);
            CREATE INDEX IF NOT EXISTS idx_comic_chapter_prog_comic ON comic_chapter_progress(comic_id, updated_at DESC);
            """
        )
        # Safe online migration for existing comics table
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(comics)").fetchall()]
        if cols and "rank_order" not in cols:
            conn.execute("ALTER TABLE comics ADD COLUMN rank_order INTEGER DEFAULT NULL")
        if cols and "bucket_type" not in cols:
            conn.execute("ALTER TABLE comics ADD COLUMN bucket_type TEXT NOT NULL DEFAULT ''")
        if cols and "bucket_key" not in cols:
            conn.execute("ALTER TABLE comics ADD COLUMN bucket_key TEXT NOT NULL DEFAULT ''")
        if cols and "chapter_count" not in cols:
            conn.execute("ALTER TABLE comics ADD COLUMN chapter_count INTEGER NOT NULL DEFAULT 1")


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
