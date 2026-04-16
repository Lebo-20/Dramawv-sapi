import asyncio
import os
import time
import logging
from telethon import TelegramClient
import config

logger = logging.getLogger(__name__)

UPLOAD_SIZE_LIMIT = 2 * 1024 * 1024 * 1024  # 2GB


class Uploader:
    def __init__(self, client: TelegramClient):
        self.client = client

    async def upload_file(self, chat_id, file_path, caption="", progress_callback=None):
        """Upload a single file to Telegram with optional progress callback."""
        file_size = os.path.getsize(file_path)
        logger.info(f"Uploading {file_path} ({file_size / 1024 / 1024:.1f} MB) to {chat_id}")

        start_time = time.time()

        async def tg_progress(current, total):
            if progress_callback:
                elapsed = time.time() - start_time
                speed = current / elapsed if elapsed > 0 else 0
                remaining = (total - current) / speed if speed > 0 else 0
                pct = int(current / total * 100)
                await progress_callback("Uploading", pct, remaining)

        await self.client.send_file(
            chat_id,
            file_path,
            caption=caption,
            supports_streaming=True,
            progress_callback=tg_progress
        )

    async def upload_with_split(self, chat_id, file_path, title, progress_callback=None):
        """Auto-split file if > 2GB and upload each part."""
        file_size = os.path.getsize(file_path)

        if file_size <= UPLOAD_SIZE_LIMIT:
            await self.upload_file(chat_id, file_path, caption=f"🎬 **{title}**", progress_callback=progress_callback)
            return 1

        # File is too large, split into parts
        logger.warning(f"{file_path} is {file_size / 1024**3:.2f} GB, splitting...")

        base = file_path.replace(".mp4", "")
        out_pattern = f"{base}_part%03d.mp4"

        split_cmd = [
            "ffmpeg", "-y", "-i", file_path,
            "-c", "copy", "-map", "0",
            "-f", "segment", "-segment_time", "3600",   # ~1hr segments
            "-reset_timestamps", "1",
            out_pattern
        ]

        proc = await asyncio.create_subprocess_exec(
            *split_cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        await proc.wait()

        parts = sorted([
            os.path.join(os.path.dirname(file_path), f)
            for f in os.listdir(os.path.dirname(file_path))
            if f.startswith(os.path.basename(base) + "_part") and f.endswith(".mp4")
        ])

        if not parts:
            logger.error("Splitting failed, uploading original...")
            await self.upload_file(chat_id, file_path, caption=f"🎬 **{title}**")
            return 1

        for i, part in enumerate(parts, 1):
            caption = f"🎬 **{title}**\n📦 Part {i}/{len(parts)}"
            await self.upload_file(chat_id, part, caption=caption, progress_callback=progress_callback)
            os.remove(part)

        return len(parts)
