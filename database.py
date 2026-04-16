import psycopg2
from psycopg2.extras import DictCursor
import config
import logging

logger = logging.getLogger(__name__)

class Database:
    def __init__(self):
        self.db_url = config.DATABASE_URL
        self._init_db()

    def _get_connection(self):
        return psycopg2.connect(self.db_url)

    def _init_db(self):
        """Create the necessary tables if they don't exist."""
        conn = self._get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS processed_dramas (
                        drama_id VARCHAR(50) PRIMARY KEY,
                        title TEXT,
                        processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
            conn.commit()
            logger.info("Database initialized successfully.")
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
        finally:
            conn.close()

    def record_exists(self, drama_id):
        conn = self._get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM processed_dramas WHERE drama_id = %s", (str(drama_id),))
                return cur.fetchone() is not None
        except Exception as e:
            logger.error(f"Error checking record: {e}")
            return False
        finally:
            conn.close()

    def add_record(self, drama_id, title):
        conn = self._get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO processed_dramas (drama_id, title) VALUES (%s, %s) ON CONFLICT (drama_id) DO NOTHING",
                    (str(drama_id), title)
                )
            conn.commit()
            logger.info(f"Recorded processed drama: {title} ({drama_id})")
        except Exception as e:
            logger.error(f"Error adding record: {e}")
        finally:
            conn.close()
