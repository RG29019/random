import os
import asyncio
import time
import logging
import aiohttp
import urllib.parse
from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.raw.types import DocumentAttributeVideo
from typing import Dict

# ===== CONFIG =====
API_ID = 24114514
API_HASH = "f05df583dec661a2b8039733e1c94529"
BOT_TOKEN = "8016015143:AAH_GyfCwwOZm3Bym7AbNh2UNGH76mZHAe4"

THUMB_DIR = "thumbnails"
DOWNLOAD_DIR = "downloads"
os.makedirs(THUMB_DIR, exist_ok=True)
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

BOT_LOOP = None
last_edit_time = {}  # Throttle progress edits
task_counter = 0     # For numbering downloads/uploads

# Task management
queued_tasks: Dict[int, dict] = {}
active_tasks: Dict[int, dict] = {}
MAX_CONCURRENT_TASKS = 3  # Number of parallel downloads/uploads

app = Client("video_rename_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# ===== Helpers =====
def get_thumb_path(user_id):
    return os.path.join(THUMB_DIR, f"{user_id}.jpg")

def get_download_path(filename):
    return os.path.join(DOWNLOAD_DIR, filename)

def sanitize_filename(filename):
    invalid_chars = ['<', '>', ':', '"', '/', '\\', '|', '?', '*']
    for char in invalid_chars:
        filename = filename.replace(char, '_')
    return filename

def parse_new_filename(text: str) -> str:
    if "-n" not in text:
        return None
    part = text.split("-n", 1)[1]
    if "-c" in part:
        filename = part.split("-c", 1)[0].strip()
    else:
        filename = part.strip()
    if not filename:
        return None
    if not filename.lower().endswith('.mp4'):
        filename += '.mp4'
    return sanitize_filename(filename)

def get_progress_bar(percent: float, length: int = 20) -> str:
    filled = int(length * percent / 100)
    empty = length - filled
    return "⬢" * filled + "⬡" * empty

async def _edit_progress(current, total, status_msg, start_time, label, task_id):
    now = time.time()
    diff = now - start_time
    if diff <= 0:
        diff = 1
    speed = current / diff
    percent = current * 100 / total
    bar = get_progress_bar(percent, 20)
    processed = current / 1024 / 1024
    total_mb = total / 1024 / 1024
    eta = (total - current) / speed if speed > 0 else 0
    elapsed = diff
    text = (
        f"Task #{task_id} - {label}\n"
        f"[{bar}] {percent:.2f}%\n"
        f"▸ Processed: {processed:.2f}MB / {total_mb:.2f}MB\n"
        f"▸ Speed: {speed/1024/1024:.2f}MB/s\n"
        f"▸ ETA: {time.strftime('%H:%M:%S', time.gmtime(eta))}\n"
        f"▸ Elapsed: {time.strftime('%H:%M:%S', time.gmtime(elapsed))}"
    )
    try:
        await status_msg.edit(text)
    except Exception as e:
        logger.error(f"Error editing progress: {e}")

def schedule_progress_edit(current, total, status_msg, start_time, label, task_id):
    now = time.time()
    msg_id = status_msg.id
    if msg_id in last_edit_time and now - last_edit_time[msg_id] < 3:
        return
    last_edit_time[msg_id] = now
    if BOT_LOOP:
        BOT_LOOP.call_soon_threadsafe(
            asyncio.create_task,
            _edit_progress(current, total, status_msg, start_time, label, task_id)
        )

# ===== Direct URL Downloader =====
async def download_from_url(url: str, download_path: str, status_msg, task_id: int, start_time: float):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    await status_msg.edit(f"❌ Task #{task_id} - Failed to fetch URL: {resp.status}")
                    return None
                total = int(resp.headers.get("Content-Length", 0))
                current = 0
                with open(download_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(1024 * 512):
                        if chunk:
                            f.write(chunk)
                            current += len(chunk)
                            schedule_progress_edit(current, total, status_msg, start_time, "Downloading", task_id)
        return download_path
    except Exception as e:
        logger.error(f"URL download failed: {e}")
        await status_msg.edit(f"❌ Task #{task_id} - Error while downloading link: {str(e)}")
        return None

# ===== Task Processing =====
async def process_task(task_id: int, client: Client, message: Message):
    try:
        status_msg = await message.reply(f"🔄 Task #{task_id} - Initializing...")
        reply = message.reply_to_message
        if not reply:
            await status_msg.edit("⚠️ Reply to a video, document or link.")
            return

        metadata = {'duration': 0, 'width': 0, 'height': 0, 'caption': None}

        text = message.text
        new_name = parse_new_filename(text)
        if "-c" in text:
            metadata['caption'] = text.split("-c", 1)[1].strip()

        start_time = time.time()
        await status_msg.edit(f"⬇️ Task #{task_id} - Downloading...")

        # Case 1: Direct HTTP link
        if reply.text and reply.text.startswith("http"):
            url = reply.text.strip()
            parsed_url = urllib.parse.unquote(url)
            filename = parsed_url.split("filename=")[-1].split("&")[0].replace('"', '')
            filename = filename.replace("Toonworld4all", "").strip()
            if not filename:
                filename = "downloaded_file.zip"
            filename = f"@Anime_Network_IN {filename}"
            download_path = get_download_path(filename)

            file_path = await download_from_url(url, download_path, status_msg, task_id, start_time)
            if not file_path:
                return
            if new_name:
                new_name = f"@Anime_Network_IN {new_name}"
                new_path = get_download_path(new_name)
                os.rename(file_path, new_path)
                file_path = new_path
            if "-c" not in text:
                metadata['caption'] = filename

        # Case 2: Telegram file (video/document)
        else:
            if reply.video:
                metadata['duration'] = reply.video.duration or 0
                metadata['width'] = reply.video.width or 0
                metadata['height'] = reply.video.height or 0
                original_filename = reply.video.file_name or "unknown_video"
            elif reply.document:
                original_filename = reply.document.file_name or "unknown_file"
                for attr in reply.document.attributes or []:
                    if isinstance(attr, DocumentAttributeVideo):
                        metadata['duration'] = attr.duration or 0
                        metadata['width'] = attr.w or 0
                        metadata['height'] = attr.h or 0
                        break
            else:
                await status_msg.edit("⚠️ Unsupported reply type.")
                return

            safe_filename = sanitize_filename(original_filename)
            download_path = get_download_path(safe_filename)

            try:
                file_path = await reply.download(
                    file_name=download_path,
                    progress=lambda c, t: schedule_progress_edit(c, t, status_msg, start_time, "Downloading", task_id)
                )
            except Exception as e:
                logger.error(f"Download failed: {e}")
                await status_msg.edit(f"❌ Task #{task_id} - Download failed: {str(e)}")
                if os.path.exists(download_path):
                    os.remove(download_path)
                return

            if new_name:
                new_path = get_download_path(new_name)
                try:
                    os.rename(file_path, new_path)
                    file_path = new_path
                except Exception as e:
                    logger.error(f"Failed to rename file: {e}")
                    await status_msg.edit(f"❌ Task #{task_id} - Failed to rename file")
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    return

        # Upload file
        await status_msg.edit(f"📤 Task #{task_id} - Starting upload...")
        thumb_path = get_thumb_path(message.from_user.id)
        if not os.path.exists(thumb_path):
            thumb_path = None
        try:
            await message.reply_video(
                video=file_path,
                caption=metadata.get('caption', f"🎥 {os.path.basename(file_path)}"),
                thumb=thumb_path,
                supports_streaming=True,
                duration=metadata['duration'],
                width=metadata['width'],
                height=metadata['height'],
                progress=lambda c, t: schedule_progress_edit(c, t, status_msg, start_time, "Uploading", task_id)
            )
            await status_msg.delete()
        except Exception as e:
            logger.error(f"Upload failed: {e}")
            await status_msg.edit(f"❌ Task #{task_id} - Upload failed: {str(e)}")
        finally:
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
            except Exception as e:
                logger.error(f"Error deleting file: {e}")

    except Exception as e:
        logger.error(f"Task error: {e}")
        await status_msg.edit(f"❌ Task #{task_id} - Error: {str(e)}")
    finally:
        active_tasks.pop(task_id, None)
        await start_next_tasks()

async def start_next_tasks():
    while len(active_tasks) < MAX_CONCURRENT_TASKS and queued_tasks:
        task_id, task_data = next(iter(queued_tasks.items()))
        queued_tasks.pop(task_id)
        active_tasks[task_id] = {
            'task': asyncio.create_task(process_task(task_id, app, task_data['message'])),
            'message': task_data['message']
        }

# ===== Commands =====
@app.on_message(filters.command("setthumb") & filters.reply)
async def set_thumbnail(client: Client, message: Message):
    if not message.reply_to_message.photo:
        await message.reply("⚠️ Reply to an image to set thumbnail.")
        return
    await message.reply_to_message.download(file_name=get_thumb_path(message.from_user.id))
    await message.reply("✅ Thumbnail saved.")

@app.on_message(filters.command("delthumb"))
async def delete_thumbnail(client: Client, message: Message):
    thumb_path = get_thumb_path(message.from_user.id)
    if os.path.exists(thumb_path):
        os.remove(thumb_path)
        await message.reply("🗑 Thumbnail deleted.")
    else:
        await message.reply("⚠️ No thumbnail found.")

@app.on_message(filters.command(["l", "leech"]) & filters.reply)
async def leech_command(client: Client, message: Message):
    global task_counter
    task_counter += 1
    task_id = task_counter
    queued_tasks[task_id] = {'message': message, 'time': time.time()}
    queue_position = len(queued_tasks)
    active_count = len(active_tasks)
    reply_text = (
        f"📝 Task #{task_id} added to queue\n"
        f"📊 Queue position: {queue_position}\n"
        f"⚡ Active tasks: {active_count}/{MAX_CONCURRENT_TASKS}"
    )
    if queue_position == 1 and active_count < MAX_CONCURRENT_TASKS:
        reply_text += "\n\n🚀 Starting your task immediately!"
    await message.reply(reply_text)
    await start_next_tasks()

@app.on_message(filters.command(["m", "mirror"]) & filters.reply)
async def mirror_command(client: Client, message: Message):
    await leech_command(client, message)

@app.on_message(filters.command("status"))
async def show_status(client: Client, message: Message):
    status_text = ["📊 Current Task Status"]
    if active_tasks:
        status_text.append("\n🔥 Active Tasks:")
        for task_id, task_data in active_tasks.items():
            status_text.append(f"▸ Task #{task_id} - Running")
    else:
        status_text.append("\n😴 No active tasks")
    if queued_tasks:
        status_text.append(f"\n📥 Queued Tasks ({len(queued_tasks)}):")
        for i, (task_id, task_data) in enumerate(queued_tasks.items(), 1):
            status_text.append(f"{i}. Task #{task_id} - Waiting")
    else:
        status_text.append("\n📭 Queue is empty")
    status_text.append(f"\n⚡ Max Parallel Tasks: {MAX_CONCURRENT_TASKS}")
    await message.reply("\n".join(status_text))

@app.on_message(filters.command("cancel"))
async def cancel_task(client: Client, message: Message):
    try:
        task_id = int(message.text.split()[1])
    except (IndexError, ValueError):
        await message.reply("⚠️ Usage: /cancel <task_id>")
        return
    if task_id in queued_tasks:
        queued_tasks.pop(task_id)
        await message.reply(f"❌ Task #{task_id} removed from queue")
    elif task_id in active_tasks:
        active_tasks[task_id]['task'].cancel()
        await message.reply(f"⏹ Task #{task_id} cancellation requested")
    else:
        await message.reply(f"⚠️ Task #{task_id} not found")

# ===== Main =====
if __name__ == "__main__":
    BOT_LOOP = asyncio.get_event_loop()
    logger.info("Starting bot with direct URL support...")
    app.run()
