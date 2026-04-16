import asyncio
import os
import time
import logging
import httpx
from telethon import Button

import config
from api_client import DramawaveAPI
from video_utils import VideoProcessor
from uploader import Uploader
from task_queue import TaskQueue, PriorityTask, HIGH_PRIORITY, LOW_PRIORITY

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_DELAYS = [0, 7200, 14400]  # 0s, 2h, 4h


def build_progress_bar(label, pct, eta=None):
    filled = int(pct / 10)
    bar = "▓" * filled + "░" * (10 - filled)
    eta_str = f" | ETA: {int(eta)}s" if eta is not None else ""
    return f"**{label}**\n[{bar}] {pct}%{eta_str}"


def extract_items_from_response(response, path="data.data.items"):
    """Safely navigate nested API response to get items list."""
    if not response:
        return []
    current = response
    for key in path.split("."):
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return []
    return current if isinstance(current, list) else []


async def process_drama(
    client,
    task: PriorityTask,
    api: DramawaveAPI,
    processor: VideoProcessor,
    uploader: Uploader,
    db,
):
    chat_id = task.chat_id
    drama_id = task.drama_id
    title = task.title
    ep_count = task.ep_count

    crf = processor.get_crf(ep_count)
    
    status_text = f"⚙️ **MEMPROSES DRAMA**\n━━━━━━━━━━━━━━━━━━━━\n🎬 Judul: **{title}**\n📺 Episode: **{ep_count}**\n🔄 Status: `Persiapan...`"
    status_msg = await client.send_message(chat_id, status_text)

    async def update_status(status_label, progress_text=""):
        try:
            new_text = (
                f"⚙️ **MEMPROSES DRAMA**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"🎬 Judul: **{title}**\n"
                f"📺 Episode: **{ep_count}**\n"
                f"🔄 Status: `{status_label}`\n"
                f"{progress_text}"
            )
            await status_msg.edit(new_text)
        except Exception:
            pass

    drama_detail = await api.get_drama_detail(drama_id)
    if not drama_detail:
        await update_status("❌ Gagal mengambil detail")
        return

    temp_drama_dir = os.path.join(config.TEMP_DIR, drama_id)
    os.makedirs(temp_drama_dir, exist_ok=True)

    downloaded_files = []

    for ep_num in range(1, ep_count + 1):
        progress_bar = build_progress_bar(
            f"⬇️ Ep {ep_num}/{ep_count}", 
            int(ep_num / ep_count * 100)
        )
        await update_status("Mendownload & Encode", f"\n{progress_bar}")

        # Get play URL with retry
        play_response = None
        for attempt in range(MAX_RETRIES):
            play_response = await api.get_play_url(drama_id, ep_num)
            if play_response:
                break
            delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
            if delay > 0:
                logger.warning(f"Retry {attempt+1} for ep {ep_num}, waiting {delay}s...")
                await asyncio.sleep(delay)

        if not play_response:
            logger.error(f"Failed to get play URL for ep {ep_num} after {MAX_RETRIES} retries")
            continue

        # Extract play data — API returns data directly under "data"
        play_data = play_response.get("data", {})

        # Get stream URL (prefer video_url, fallback to external_audio_h264_m3u8)
        stream_url = (
            play_data.get("video_url")
            or play_data.get("external_audio_h264_m3u8")
            or play_data.get("m3u8_url")
        )

        if not stream_url:
            logger.warning(f"No stream URL found for ep {ep_num}")
            continue

        # Get subtitle — prioritize id-ID
        subtitle_list = play_data.get("subtitle_list", [])
        subtitle_info = None
        for sub in subtitle_list:
            if sub.get("language") in ("id-ID", "id"):
                subtitle_info = sub
                break
        # Fallback: first available subtitle
        if not subtitle_info and subtitle_list:
            subtitle_info = subtitle_list[0]

        ep_output = os.path.join(temp_drama_dir, f"ep{ep_num:03d}.mp4")
        subtitle_local = None

        if subtitle_info:
            sub_url = subtitle_info.get("subtitle", "")
            if sub_url:
                sub_path = os.path.join(temp_drama_dir, f"ep{ep_num:03d}.srt")
                await update_status(f"⬇️ Downloading Sub Ep {ep_num}")
                if await processor.download_file(sub_url, sub_path):
                    subtitle_local = sub_path

        temp_vid = os.path.join(temp_drama_dir, f"raw_ep{ep_num:03d}.mp4")
        if stream_url:
            await update_status("ARIA2C", build_progress_bar(f"⬇️ Downloading Ep {ep_num}", 50))
            if not await processor.download_file(stream_url, temp_vid):
                logger.error(f"aria2c failed for ep {ep_num}")
                continue
        
        await update_status("🔥 BURNING SUB", f"\n{progress_bar}")
        ret = -1
        if subtitle_local and os.path.exists(subtitle_local):
            ret = await processor.download_and_burn(
                temp_vid, subtitle_local, ep_output, crf=crf
            )
        else:
            # Simple remux/copy since we already downloaded it
             import shutil
             shutil.move(temp_vid, ep_output)
             ret = 0

        # Remove temp raw file
        if os.path.exists(temp_vid):
            try: os.remove(temp_vid)
            except: pass

        if ret == 0 and os.path.exists(ep_output):
            downloaded_files.append(ep_output)
            logger.info(f"Episode {ep_num} done.")
        else:
            logger.warning(f"Episode {ep_num} encoding failed (exit code: {ret}).")

    if not downloaded_files:
        await update_status("❌ Gagal total", "\nSemua episode gagal diunduh.")
        _cleanup(temp_drama_dir)
        return

    # Merge episodes
    await update_status("🔗 Menggabungkan", f"\n{build_progress_bar('Merging', 50)}")
    merged_path = os.path.join(config.OUTPUT_DIR, f"{drama_id}.mp4")
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    if len(downloaded_files) == 1:
        import shutil
        shutil.move(downloaded_files[0], merged_path)
    else:
        ret = await processor.merge_episodes(downloaded_files, merged_path)
        if ret != 0:
            await update_status("❌ Gagal merge")
            _cleanup(temp_drama_dir)
            return

    async def upload_progress(stage, pct, eta=None):
        bar = build_progress_bar(f"📤 {stage}", pct, eta)
        await update_status("Uploading", f"\n{bar}")

    parts = await uploader.upload_with_split(
        chat_id,
        merged_path,
        title=title,
        progress_callback=upload_progress
    )

    if db:
        db.add_record(drama_id, title)

    await update_status("✅ Berhasil Diunggah", f"\nTotal: **{parts} part**")

    # Cleanup
    _cleanup(temp_drama_dir)
    if os.path.exists(merged_path):
        os.remove(merged_path)


def _cleanup(path):
    import shutil
    if os.path.exists(path):
        shutil.rmtree(path, ignore_errors=True)
        logger.info(f"Cleaned up: {path}")


def register_handlers(client, queue: TaskQueue, api: DramawaveAPI, processor: VideoProcessor, uploader: Uploader, db):
    from telethon import events

    def make_processor(priority):
        async def _process(task: PriorityTask):
            await process_drama(client, task, api, processor, uploader, db)
        return _process

    # ─── /update ─────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern="/update"))
    async def update_handler(event):
        if event.sender_id != config.ADMIN_ID:
            return

        msg = await event.respond("🔄 **UPDATE BOT SYSTEM**\n━━━━━━━━━━━━━━━━━━━━\n⏳ Mengambil update dari GitHub...")
        
        try:
            # 1. Git pull
            import subprocess
            process = subprocess.Popen(["git", "pull"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            stdout, stderr = await asyncio.get_event_loop().run_in_executor(None, process.communicate)
            
            if process.returncode != 0:
                await msg.edit(f"❌ **Git Pull Gagal**\n`{stderr.decode()}`")
                return

            await msg.edit("🔄 **UPDATE BOT SYSTEM**\n━━━━━━━━━━━━━━━━━━━━\n📦 Menginstall dependency terbaru...")
            
            # 2. Pip install
            process = subprocess.Popen(["pip", "install", "-r", "requirements.txt"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            await asyncio.get_event_loop().run_in_executor(None, process.communicate)

            await msg.edit("🔄 **UPDATE BOT SYSTEM**\n━━━━━━━━━━━━━━━━━━━━\n♻️ Restarting bot...")
            await asyncio.sleep(2)
            
            # 3. Restart process
            import sys
            os.execv(sys.executable, ['python'] + sys.argv)
            
        except Exception as e:
            await msg.edit(f"❌ **Update Error:**\n`{str(e)}`")

    # ─── /start ──────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern="/start"))
    async def start_handler(event):
        await event.respond(
            "🎬 **Dramawave Bot**\n\n"
            "Perintah tersedia:\n"
            "• `/search <judul>` — Cari drama\n"
            "• `/id <drama_id>` — Unduh drama langsung\n"
            "• `/queue` — Status antrian\n"
            "• `/hot` — Drama trending"
        )

    # ─── /search ─────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"/search (.+)"))
    async def search_handler(event):
        query = event.pattern_match.group(1).strip()
        await show_search_page(event, query, 1)

    async def show_search_page(event, query, page, msg=None):
        if not msg:
            msg = await event.respond(f"🔍 Mencari: **{query}** (Hal {page})...")
        else:
            await msg.edit(f"🔍 Mencari: **{query}** (Hal {page})...")

        results = await api.search(query) # Note: API might support page/offset, but we can slice
        dramas = extract_items_from_response(results, "data.data.items")

        if not dramas:
            await msg.edit("❌ Tidak ada hasil ditemukan.")
            return

        per_page = 5
        total_items = len(dramas)
        total_pages = (total_items + per_page - 1) // per_page
        
        # Slice for current page
        start = (page - 1) * per_page
        end = start + per_page
        current_items = dramas[start:end]

        if not current_items:
            await msg.edit("❌ Halaman tidak ditemukan.")
            return

        buttons = []
        text = f"🎬 **Hasil Pencarian: {query}**\n"
        text += f"━━━━━━━━━━━━━━━━━━━━\n"
        
        for i, d in enumerate(current_items, 1):
            name = d.get("name", "Unknown")
            eps = d.get("episode_count", "?")
            did = d.get("id", "")
            index = start + i
            text += f"{index}. **{name}** `{eps} eps`\n"
            # Title button with blue emoji for "color"
            buttons.append([Button.inline(f"📘 {name[:35]}", data=f"detail:{did}")])

        text += f"━━━━━━━━━━━━━━━━━━━━\n"
        text += f"📄 Hal **{page}** / **{total_pages}**"

        # Pagination Controls
        nav_row = []
        if page > 1:
            nav_row.append(Button.inline("◀️ Back", data=f"spage:{query}:{page-1}"))
        if page < total_pages:
            nav_row.append(Button.inline("Next ▶️", data=f"spage:{query}:{page+1}"))
        
        if nav_row:
            buttons.append(nav_row)

        # Page Number Row with orange dots for "color"
        if total_pages > 1:
            page_row = []
            for p in range(1, total_pages + 1):
                label = f"🔸{p}🔸" if p == page else str(p)
                page_row.append(Button.inline(label, data=f"spage:{query}:{p}"))
            
            for i in range(0, len(page_row), 8):
                buttons.append(page_row[i:i+8])

        await msg.edit(text, buttons=buttons)

    # ─── Inline Button: search pagination ─────────────────────────
    @client.on(events.CallbackQuery(pattern=rb"spage:([^:]+):(.+)"))
    async def search_page_callback(event):
        try:
            parts = event.data.decode().split(":")
            query = parts[1]
            page = int(parts[2])
            await event.answer(f"Halaman {page}")
            await show_search_page(event, query, page, msg=await event.get_message())
        except Exception as e:
            logger.error(f"Spage error: {e}")
            await event.answer("Gagal memuat halaman.")


    # ─── Inline Button: detail ─────────────────────────────────────
    @client.on(events.CallbackQuery(pattern=rb"detail:(.+)"))
    async def detail_handler(event):
        drama_id = event.data.decode().split(":", 1)[1]
        await event.answer("⏳ Mengambil detail...")

        detail = await api.get_drama_detail(drama_id)
        if not detail:
            await event.respond("❌ Gagal mengambil detail.")
            return

        # API structure: {"data": {"info": {...}}}
        info = detail.get("data", {}).get("info", {})
        title = info.get("name", "Unknown")
        synopsis = info.get("desc", "Tidak ada sinopsis.")
        ep_count = info.get("episode_count", "?")
        cover_url = info.get("cover", "")
        tags = info.get("content_tags", [])
        views = info.get("view_count", 0)
        follows = info.get("follow_count", 0)
        status_map = {1: "🟡 Ongoing", 2: "🟢 Selesai"}
        status_text = status_map.get(info.get("finish_status"), "❓ Unknown")

        # Build tag string
        tag_str = ""
        if tags:
            clean_tags = [t.replace("{{", "").replace("}}", "") for t in tags[:5]]
            tag_str = f"🏷 **Tag:** {', '.join(clean_tags)}\n"

        text = (
            f"🎬 **{title}**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📺 Episode: **{ep_count}**\n"
            f"📊 Status: {status_text}\n"
            f"👁 Views: **{views:,}**\n"
            f"❤️ Followers: **{follows:,}**\n"
            f"{tag_str}"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📝 **Sinopsis:**\n{synopsis}\n"
        )

        buttons = [[
            Button.inline("📥 Download", data=f"dl:{drama_id}:{event.chat_id}"),
            Button.inline("🔴 Tutup", data=f"back:{drama_id}")
        ]]

        if cover_url:
            # Download cover and convert to JPG to avoid sticker issue
            cover_path = os.path.join(config.TEMP_DIR, f"cover_{drama_id}.jpg")
            try:
                async with httpx.AsyncClient(timeout=15) as http:
                    r = await http.get(cover_url)
                    if r.status_code == 200:
                        from io import BytesIO
                        from PIL import Image
                        img = Image.open(BytesIO(r.content))
                        img = img.convert("RGB")
                        img.save(cover_path, "JPEG", quality=95)

                # Send photo with caption (limit 1024 for photo captions)
                caption = text
                if len(caption) > 1024:
                    caption = caption[:1021] + "..."

                await event.respond(
                    caption,
                    file=cover_path,
                    buttons=buttons
                )
                # Cleanup cover file
                if os.path.exists(cover_path):
                    os.remove(cover_path)
            except Exception as e:
                logger.warning(f"Cover download/convert failed: {e}")
                # Fallback to text only
                await event.respond(text, buttons=buttons)
        else:
            await event.respond(text, buttons=buttons)

    # ─── Inline Button: back ───────────────────────────────────────
    @client.on(events.CallbackQuery(pattern=rb"back:(.+)"))
    async def back_handler(event):
        try:
            await event.delete()
        except Exception:
            await event.answer("Tutup.", alert=False)

    # ─── Inline Button: download ──────────────────────────────────
    @client.on(events.CallbackQuery(pattern=rb"dl:([^:]+):(.+)"))
    async def inline_dl_handler(event):
        parts = event.data.decode().split(":")
        drama_id = parts[1]
        chat_id = int(parts[2])

        detail = await api.get_drama_detail(drama_id)
        if not detail:
            await event.answer("❌ Gagal mendapatkan info drama.", alert=True)
            return

        info = detail.get("data", {}).get("info", {})
        title = info.get("name", drama_id)
        ep_count = info.get("episode_count", 1)

        if db and db.record_exists(drama_id):
            await event.answer(f"⚠️ {title} sudah ada di database!", alert=True)
            return

        if queue.is_queued(drama_id):
            await event.answer("⚠️ Sudah ada di antrian!", alert=True)
            return

        task = PriorityTask(
            priority=HIGH_PRIORITY,
            drama_id=drama_id,
            title=title,
            chat_id=chat_id,
            ep_count=ep_count,
            coro_factory=make_processor(HIGH_PRIORITY)
        )
        added = await queue.put(task)
        if added:
            await event.answer(f"✅ {title} ditambahkan ke antrian!", alert=False)
        else:
            await event.answer("⚠️ Sudah ada di antrian!", alert=True)

    # ─── /id ─────────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"/id (.+)"))
    async def id_handler(event):
        drama_id = event.pattern_match.group(1).strip()
        msg = await event.respond(f"⏳ Mengambil info `{drama_id}`...")

        detail = await api.get_drama_detail(drama_id)
        if not detail:
            await msg.edit(f"❌ Drama dengan ID `{drama_id}` tidak ditemukan.")
            return

        info = detail.get("data", {}).get("info", {})
        title = info.get("name", drama_id)
        ep_count = info.get("episode_count", 1)

        if db and db.record_exists(drama_id):
            await msg.edit(f"⚠️ **{title}** sudah ada di database!")
            return

        if queue.is_queued(drama_id):
            await msg.edit(f"⚠️ **{title}** sudah ada di antrian!")
            return

        task = PriorityTask(
            priority=HIGH_PRIORITY,
            drama_id=drama_id,
            title=title,
            chat_id=event.chat_id,
            ep_count=ep_count,
            coro_factory=make_processor(HIGH_PRIORITY)
        )
        added = await queue.put(task)
        if added:
            await msg.edit(
                f"✅ **{title}** ({ep_count} eps) ditambahkan ke antrian (Prioritas Tinggi)!"
            )
        else:
            await msg.edit(f"⚠️ **{title}** sudah ada di antrian.")

    # ─── /queue ──────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern="/queue"))
    async def queue_handler(event):
        await event.respond(
            f"📊 **Status Antrian Dramawave**\n\n"
            f"🔄 Sedang berjalan: **{queue.active_count}**\n"
            f"⏳ Menunggu: **{queue.pending_count}**"
        )

    # ─── /hot ────────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern="/hot"))
    async def hot_command_handler(event):
        await show_hot_page(event, 1)

    async def show_hot_page(event, page, msg=None):
        label = "🔥 Trending Drama"
        if not msg:
            msg = await event.respond(f"⏳ Memuat {label} (Hal {page})...")
        else:
            await msg.edit(f"⏳ Memuat {label} (Hal {page})...")

        data = await api.get_hot_search()
        items = extract_items_from_response(data, "data.items")

        if not items:
            await msg.edit("❌ Tidak dapat memuat drama trending.")
            return

        per_page = 5
        total_items = len(items)
        total_pages = (total_items + per_page - 1) // per_page
        
        start = (page - 1) * per_page
        end = start + per_page
        current_items = items[start:end]

        if not current_items:
            await msg.edit("❌ Halaman tidak ditemukan.")
            return

        buttons = []
        text = f"🔥 **Drama Trending**\n"
        text += f"━━━━━━━━━━━━━━━━━━━━\n"
        for i, d in enumerate(current_items, 1):
            name = d.get("name", "Unknown")
            eps = d.get("episode_count", "?")
            did = d.get("id", "")
            index = start + i
            text += f"{index}. **{name}** `{eps} eps`\n"
            buttons.append([Button.inline(f"🔥 {name[:35]}", data=f"detail:{did}")])

        text += f"━━━━━━━━━━━━━━━━━━━━\n"
        text += f"📄 Hal **{page}** / **{total_pages}**"

        nav_row = []
        if page > 1:
            nav_row.append(Button.inline("◀️ Back", data=f"hpage:{page-1}"))
        if page < total_pages:
            nav_row.append(Button.inline("Next ▶️", data=f"hpage:{page+1}"))
        
        if nav_row:
            buttons.append(nav_row)

        if total_pages > 1:
            page_row = []
            for p in range(1, total_pages + 1):
                btn_label = f"🔸{p}🔸" if p == page else str(p)
                page_row.append(Button.inline(btn_label, data=f"hpage:{p}"))
            for i in range(0, len(page_row), 8):
                buttons.append(page_row[i:i+8])

        await msg.edit(text, buttons=buttons)

    # ─── Inline Button: hot pagination ───────────────────────────
    @client.on(events.CallbackQuery(pattern=rb"hpage:(.+)"))
    async def hot_page_callback(event):
        try:
            page = int(event.data.decode().split(":")[1])
            await event.answer(f"Halaman {page}")
            await show_hot_page(event, page, msg=await event.get_message())
        except Exception as e:
            logger.error(f"Hpage error: {e}")
            await event.answer("Gagal memuat halaman.")

