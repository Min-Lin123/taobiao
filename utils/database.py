import sqlite3
import logging

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path="data.db"):
        self.db_path = db_path
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self._migrate()

    def _migrate(self):
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                link TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL,
                date TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(title, link)
            )
            """
        )
        cols = [row["name"] for row in
                self.connection.execute("PRAGMA table_info(announcements)").fetchall()]
        if "platform" not in cols:
            with self.connection:
                self.connection.execute("ALTER TABLE announcements ADD COLUMN platform TEXT NOT NULL DEFAULT ''")
            logger.info("数据库已迁移: 添加 platform 列")

    def insert_announcement(self, title, link, platform, source, date):
        try:
            with self.connection:
                self.connection.execute(
                    "INSERT OR IGNORE INTO announcements (title, link, platform, source, date) VALUES (?, ?, ?, ?, ?)",
                    (title, link, platform, source, date)
                )
        except sqlite3.Error as e:
            logger.error(f"数据库插入错误: {e}")

    def fetch_all_announcements(self, page=1, per_page=50):
        offset = (page - 1) * per_page
        rows = self.connection.execute(
            "SELECT * FROM announcements ORDER BY date DESC LIMIT ? OFFSET ?",
            (per_page, offset)
        ).fetchall()
        return [dict(row) for row in rows]

    def count_announcements(self):
        row = self.connection.execute("SELECT COUNT(*) as cnt FROM announcements").fetchone()
        return row["cnt"]

    def search_announcements(self, keyword=None, platform=None, source=None,
                             date_from=None, date_to=None, page=1, per_page=50):
        conditions = []
        params = []

        if keyword:
            conditions.append("title LIKE ?")
            params.append(f"%{keyword}%")
        if platform:
            conditions.append("platform = ?")
            params.append(platform)
        if source:
            conditions.append("source LIKE ?")
            params.append(f"%{source}%")
        if date_from:
            conditions.append("date >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("date <= ?")
            params.append(date_to)

        where = " AND ".join(conditions) if conditions else "1=1"

        count_sql = f"SELECT COUNT(*) as cnt FROM announcements WHERE {where}"
        total = self.connection.execute(count_sql, params).fetchone()["cnt"]

        offset = (page - 1) * per_page
        data_sql = f"SELECT * FROM announcements WHERE {where} ORDER BY date DESC LIMIT ? OFFSET ?"
        rows = self.connection.execute(data_sql, params + [per_page, offset]).fetchall()

        return [dict(row) for row in rows], total

    def get_platforms(self):
        rows = self.connection.execute(
            "SELECT DISTINCT platform FROM announcements WHERE platform != '' ORDER BY platform"
        ).fetchall()
        return [r["platform"] for r in rows]

    def close(self):
        if self.connection:
            self.connection.close()
            self.connection = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
