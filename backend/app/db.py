import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .config import (
    ANIME_CACHE_DIR,
    ANIME_COVERS_DIR,
    COMIC_COVERS_DIR,
    COVERS_DIR,
    DATA_DIR,
    DB_PATH,
    SUBS_CACHE_DIR,
    THUMBS_DIR,
)


def ensure_dirs() -> None:
    for d in (DATA_DIR, THUMBS_DIR, COVERS_DIR, COMIC_COVERS_DIR, SUBS_CACHE_DIR, ANIME_COVERS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        ANIME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Allow local dev environments where /data doesn't exist yet
        pass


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


def _migrate_progress_tables(conn: sqlite3.Connection) -> None:
    """Losslessly migrate single-user progress tables to multi-user (user_id=1 for legacy rows)."""
    # 1. play_progress
    pp_cols = [r["name"] for r in conn.execute("PRAGMA table_info(play_progress)").fetchall()]
    if pp_cols and "user_id" not in pp_cols:
        conn.executescript(
            """
            CREATE TABLE play_progress_v2 (
                user_id INTEGER NOT NULL DEFAULT 1,
                file_id INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
                item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                position_sec REAL NOT NULL DEFAULT 0,
                duration_sec REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                audio_index INTEGER,
                subtitle_key TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, file_id)
            );
            INSERT INTO play_progress_v2(user_id, file_id, item_id, position_sec, duration_sec, completed, audio_index, subtitle_key, updated_at)
            SELECT 1, file_id, item_id, position_sec, duration_sec, completed, audio_index, subtitle_key, updated_at
            FROM play_progress;
            DROP TABLE play_progress;
            ALTER TABLE play_progress_v2 RENAME TO play_progress;
            """
        )

    # 2. comic_progress
    cp_cols = [r["name"] for r in conn.execute("PRAGMA table_info(comic_progress)").fetchall()]
    if cp_cols and "user_id" not in cp_cols:
        conn.executescript(
            """
            CREATE TABLE comic_progress_v2 (
                user_id INTEGER NOT NULL DEFAULT 1,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, comic_id)
            );
            INSERT INTO comic_progress_v2(user_id, comic_id, page_index, updated_at)
            SELECT 1, comic_id, page_index, updated_at FROM comic_progress;
            DROP TABLE comic_progress;
            ALTER TABLE comic_progress_v2 RENAME TO comic_progress;
            """
        )

    # 3. comic_chapter_progress
    ccp_cols = [r["name"] for r in conn.execute("PRAGMA table_info(comic_chapter_progress)").fetchall()]
    if ccp_cols and "user_id" not in ccp_cols:
        conn.executescript(
            """
            CREATE TABLE comic_chapter_progress_v2 (
                user_id INTEGER NOT NULL DEFAULT 1,
                chapter_id INTEGER NOT NULL REFERENCES comic_chapters(id) ON DELETE CASCADE,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, chapter_id)
            );
            INSERT INTO comic_chapter_progress_v2(user_id, chapter_id, comic_id, page_index, updated_at)
            SELECT 1, chapter_id, comic_id, page_index, updated_at FROM comic_chapter_progress;
            DROP TABLE comic_chapter_progress;
            ALTER TABLE comic_chapter_progress_v2 RENAME TO comic_chapter_progress;
            """
        )


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                display_name TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                can_access_private INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL DEFAULT 0,
                last_login_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS user_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL,
                user_agent TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL DEFAULT 0
            );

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
                user_id INTEGER NOT NULL DEFAULT 1,
                file_id INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
                item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                position_sec REAL NOT NULL DEFAULT 0,
                duration_sec REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                audio_index INTEGER,
                subtitle_key TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, file_id)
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
                user_id INTEGER NOT NULL DEFAULT 1,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, comic_id)
            );

            CREATE TABLE IF NOT EXISTS comic_chapter_progress (
                user_id INTEGER NOT NULL DEFAULT 1,
                chapter_id INTEGER NOT NULL REFERENCES comic_chapters(id) ON DELETE CASCADE,
                comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, chapter_id)
            );

            -- Online Anime (AnimeFlow-compatible) tables
            CREATE TABLE IF NOT EXISTS anime_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_key TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                icon_url TEXT NOT NULL DEFAULT '',
                api_level INTEGER NOT NULL DEFAULT 1,
                version TEXT NOT NULL DEFAULT '1.0.0',
                rule_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                priority INTEGER NOT NULL DEFAULT 100,
                use_clash INTEGER NOT NULL DEFAULT 0,
                force_proxy INTEGER NOT NULL DEFAULT 0,
                is_private INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS anime_follows (
                user_id INTEGER NOT NULL,
                subject_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                title_cn TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                total_episodes INTEGER NOT NULL DEFAULT 0,
                air_weekday INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'watching',
                auto_cache INTEGER NOT NULL DEFAULT 0,
                preferred_source_key TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, subject_id)
            );

            CREATE TABLE IF NOT EXISTS anime_progress (
                user_id INTEGER NOT NULL,
                subject_id INTEGER NOT NULL,
                ep_sort REAL NOT NULL,
                ep_id INTEGER NOT NULL DEFAULT 0,
                ep_title TEXT NOT NULL DEFAULT '',
                subject_title TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                position_sec REAL NOT NULL DEFAULT 0,
                duration_sec REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                last_source_key TEXT NOT NULL DEFAULT '',
                last_line_name TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, subject_id, ep_sort)
            );

            CREATE TABLE IF NOT EXISTS anime_cache_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_id INTEGER NOT NULL,
                subject_title TEXT NOT NULL,
                ep_sort REAL NOT NULL,
                ep_title TEXT NOT NULL DEFAULT '',
                source_key TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                progress_pct REAL NOT NULL DEFAULT 0,
                file_path TEXT NOT NULL DEFAULT '',
                file_size INTEGER NOT NULL DEFAULT 0,
                error_msg TEXT NOT NULL DEFAULT '',
                requested_by INTEGER NOT NULL DEFAULT 1,
                last_accessed_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                UNIQUE(subject_id, ep_sort)
            );

            CREATE TABLE IF NOT EXISTS anime_bgm_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS media_libraries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lib_key TEXT UNIQUE NOT NULL,
                label TEXT NOT NULL,
                root_path TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'movie',
                is_private INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 100,
                created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );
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

        # Safe online migration for anime_sources.is_private
        as_cols = [r["name"] for r in conn.execute("PRAGMA table_info(anime_sources)").fetchall()]
        if as_cols and "is_private" not in as_cols:
            conn.execute("ALTER TABLE anime_sources ADD COLUMN is_private INTEGER NOT NULL DEFAULT 0")

        # Safe online migration for anime_cache_tasks.last_accessed_at (for LRU 100GB eviction)
        ac_cols = [r["name"] for r in conn.execute("PRAGMA table_info(anime_cache_tasks)").fetchall()]
        if ac_cols and "last_accessed_at" not in ac_cols:
            conn.execute("ALTER TABLE anime_cache_tasks ADD COLUMN last_accessed_at INTEGER NOT NULL DEFAULT 0")

        # Safe online migration for single-user -> multi-user progress tables
        _migrate_progress_tables(conn)

        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_items_lib ON media_items(library_key, is_private);
            CREATE INDEX IF NOT EXISTS idx_files_item ON media_files(item_id, season_num, episode_num);
            CREATE INDEX IF NOT EXISTS idx_progress_updated ON play_progress(user_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_comics_private ON comics(is_private, added_at DESC);
            CREATE INDEX IF NOT EXISTS idx_comic_rankings_bucket ON comic_rankings(bucket_type, bucket_key, rank_order);
            CREATE INDEX IF NOT EXISTS idx_comic_chapters_comic ON comic_chapters(comic_id, chapter_index);
            CREATE INDEX IF NOT EXISTS idx_comic_chapter_prog_comic ON comic_chapter_progress(user_id, comic_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id, expires_at);
            CREATE INDEX IF NOT EXISTS idx_anime_follows_user ON anime_follows(user_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_anime_progress_user ON anime_progress(user_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_anime_cache_subject ON anime_cache_tasks(subject_id, ep_sort);
            CREATE INDEX IF NOT EXISTS idx_anime_cache_status ON anime_cache_tasks(status, updated_at DESC);
            """
        )


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
