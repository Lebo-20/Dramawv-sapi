import asyncio
import logging
import os
import shutil

from telethon import TelegramClient
from telethon.sessions import StringSession

import config
from api_client import DramawaveAPI
from video_utils import VideoProcessor
from uploader import Uploader
from task_queue import TaskQueue, PriorityTask, LOW_PRIORITY
from bot_handlers import register_handlers

try:
    from database import Database
    db = Database()
except Exception as e:
    logger.error(f"PostgreSQL Database error: {e}")
    db = None

# ─── Logging Setup ─────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(config.LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("dramawave_bot")


# ─── Startup Cleanup ───────────────────────────────────────────────
def startup_cleanup():
    for d in [config.TEMP_DIR, config.OUTPUT_DIR]:
        if os.path.exists(d):
            shutil.rmtree(d, ignore_errors=True)
            logger.info(f"Cleaned up: {d}")
        os.makedirs(d, exist_ok=True)


# ─── Auto-Scanner ──────────────────────────────────────────────────
SCAN_TABS = ["popular", "new", "recommend"]
SCAN_INTERVAL = 1800  # 30 minutes


async def auto_scanner(api: DramawaveAPI, queue: TaskQueue, client: TelegramClient, processor: VideoProcessor):
    """Periodically scan feed tabs and queue unseen dramas."""
    await asyncio.sleep(60)  # Initial delay before first scan

    while True:
        logger.info("🔍 Auto-scan started...")
        for tab in SCAN_TABS:
            try:
                result = await api.get_feed(tab=tab, page=1)
                # Feed API: {"data": {"items": [{"type":"banner","items":[...]}, {"type":"list","items":[...]}]}}
                modules = (result or {}).get("data", {}).get("items", [])

                # Flatten all drama items from all modules
                all_dramas = []
                for module in modules:
                    if isinstance(module, dict):
                        inner_items = module.get("items", [])
                        if isinstance(inner_items, list):
                            all_dramas.extend(inner_items)

                for drama in all_dramas:
                    did = drama.get("id") or drama.get("key")
                    title = drama.get("name") or drama.get("title", str(did))
                    ep_count = drama.get("episode_count", 1)

                    if not did:
                        continue
                    if db and db.record_exists(did):
                        continue
                    if queue.is_queued(did):
                        continue

                    def make_coro():
                        from bot_handlers import process_drama
                        from uploader import Uploader as _Up
                        _uploader = _Up(client)
                        async def _run(task: PriorityTask):
                            await process_drama(client, task, api, processor, _uploader, db)
                        return _run

                    task = PriorityTask(
                        priority=LOW_PRIORITY,
                        drama_id=did,
                        title=title,
                        chat_id=config.AUTO_CHANNEL,
                        ep_count=ep_count,
                        coro_factory=make_coro()
                    )
                    added = await queue.put(task)
                    if added:
                        logger.info(f"[AUTO] Queued: {title} ({ep_count} eps)")
            except Exception as e:
                logger.error(f"Auto-scan error for tab '{tab}': {e}", exc_info=True)

        logger.info(f"🔍 Auto-scan done. Next scan in {SCAN_INTERVAL // 60} minutes.")
        await asyncio.sleep(SCAN_INTERVAL)


# ─── Main Entry Point ──────────────────────────────────────────────
async def main():
    startup_cleanup()

    client = TelegramClient(
        "dramawave_session",
        config.API_ID,
        config.API_HASH
    )

    await client.start(bot_token=config.BOT_TOKEN)
    logger.info("✅ Dramawave Bot started!")

    api = DramawaveAPI()
    processor = VideoProcessor()
    uploader = Uploader(client)
    queue = TaskQueue(max_workers=config.MAX_WORKERS)

    # Register all handlers
    register_handlers(client, queue, api, processor, uploader, db)

    # Start queue workers
    await queue.start(num_workers=config.MAX_WORKERS)

    # Notify admin
    await client.send_message(config.ADMIN_ID, "🤖 **Dramawave Bot aktif!**\nKetik /start untuk memulai.")

    # Start auto-scanner in background
    asyncio.create_task(auto_scanner(api, queue, client, processor))

    logger.info("🚀 Bot is running. Press Ctrl+C to stop.")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
