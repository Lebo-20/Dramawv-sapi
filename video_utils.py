import subprocess
import os
import re
import asyncio
import logging
import config

logger = logging.getLogger(__name__)

class VideoProcessor:
    def __init__(self, temp_dir=config.TEMP_DIR):
        self.temp_dir = temp_dir
        os.makedirs(temp_dir, exist_ok=True)

    async def _run_command(self, cmd, progress_callback=None):
        logger.info(f"Running command: {' '.join(cmd)}")
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        async def log_stderr(stderr):
            while True:
                line = await stderr.readline()
                if not line:
                    break
                line_str = line.decode().strip()
                # Optional: Parse FFmpeg output for progress mapping
                if progress_callback:
                    # Very basic progress parsing (time=XX)
                    match = re.search(r"time=(\d+:\d+:\d+.\d+)", line_str)
                    if match:
                        await progress_callback(match.group(1))

        await asyncio.gather(process.wait(), log_stderr(process.stderr))
        return process.returncode

    async def download_file(self, url, output_path, connections=16):
        """Download a file using aria2c for maximum speed."""
        logger.info(f"Downloading with aria2c: {url} -> {output_path}")
        cmd = [
            'aria2c', '--continue=true', '--max-connection-per-server=' + str(connections),
            '--split=' + str(connections), '--min-split-size=1M', 
            '--user-agent=Mozilla/5.0', '--out', os.path.basename(output_path),
            '--dir', os.path.dirname(output_path), url
        ]
        
        # Note: aria2c might rename if file exists. We use --out to be sure.
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        
        if process.returncode != 0:
            logger.error(f"aria2c failed with code {process.returncode}: {stderr.decode()}")
            return False
        return True

    def get_crf(self, ep_count):
        if ep_count > 25: return "26"
        if ep_count > 10: return "24"
        return "22"

    async def download_and_burn(self, stream_path, subtitle_path, output_path, crf="22", progress_callback=None):
        """
        Burn subtitles into video. 
        stream_path and subtitle_path should be local for best results.
        """
        # Escape paths for ffmpeg filter
        sub_path_esc = subtitle_path.replace("\\", "/").replace(":", "\\:")
        
        cmd = [
            'ffmpeg', '-y', '-i', stream_path,
            '-vf', f"subtitles='{sub_path_esc}':force_style='{config.SUBTITLE_STYLE}'",
            '-c:v', 'libx264', '-crf', crf, '-preset', 'veryfast',
            '-c:a', 'aac', '-b:a', '128k',
            output_path
        ]
        
        return await self._run_command(cmd, progress_callback)

    async def merge_episodes(self, file_list, output_path, progress_callback=None):
        # Create a concat list file
        list_file_path = os.path.join(self.temp_dir, "concat_list.txt")
        with open(list_file_path, "w", encoding="utf-8") as f:
            for file in file_list:
                f.write(f"file '{os.path.abspath(file)}'\n")
        
        cmd = [
            'ffmpeg', '-y', '-f', 'concat', '-safe', '0',
            '-i', list_file_path, '-c', 'copy', output_path
        ]
        
        res = await self._run_command(cmd, progress_callback)
        if os.path.exists(list_file_path):
            os.remove(list_file_path)
        return res

    async def split_video(self, input_path, part_size_mb=1900):
        # Returns list of split parts
        file_size = os.path.getsize(input_path) / (1024 * 1024)
        if file_size <= part_size_mb:
            return [input_path]

        logger.info(f"Splitting {input_path} into fragments of {part_size_mb}MB")
        # For simplicity, we can use 'ffmpeg' with segments or 'split'
        # segmenting is safer for video
        output_pattern = input_path.replace(".mp4", "_part%03d.mp4")
        cmd = [
            'ffmpeg', '-y', '-i', input_path,
            '-c', 'copy', '-map', '0',
            '-segment_time', '00:30:00', # 30 min segments is a guess, better calculation needed for size
            '-f', 'segment', '-reset_timestamps', '1',
            output_pattern
        ]
        # Actually, split by size is harder in ffmpeg without re-encoding.
        # A better way is to use a tool like 'mp4box' or calculate duration and split.
        
        # Simplistic split approach:
        await self._run_command(cmd)
        
        parts = []
        dir_name = os.path.dirname(input_path)
        base_name = os.path.basename(input_path).replace(".mp4", "_part")
        for f in os.listdir(dir_name):
            if f.startswith(base_name) and f.endswith(".mp4"):
                parts.append(os.path.join(dir_name, f))
        
        return sorted(parts)
