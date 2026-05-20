import asyncio
import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import uvicorn

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("yt-downloader")

DOWNLOAD_DIR: Path = Path("./downloads")
MAX_CONCURRENT_DOWNLOADS: int = 3
FFMPEG_BITRATE: str = "192k"
FFMPEG_SAMPLE_RATE: str = "44100"

DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)

download_registry: dict[str, Path] = {}
registry_lock = asyncio.Lock()

class DownloadRequest(BaseModel):
    urls: list[str] = Field(
        ..., min_length=1, description="Список YouTube URL для загрузки"
    )
    type: str = Field(
        default="audio",
        pattern=r"^(audio|video)$",
        description="Тип контента: 'audio' или 'video'",
    )


class DownloadResult(BaseModel):
    url: str
    title: str
    download_id: str | None = None
    filename: str
    file_size_mb: float
    error: str | None = None


app = FastAPI(
    title="YouTube Audio Downloader",
    version="2.0",
    description="Скачивает аудио с YouTube и отдаёт файл с автоудалением",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def check_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg не найден. Установите ffmpeg и добавьте его в PATH.")


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = "".join(c for c in name if c.isalnum() or c in " _-.").strip()
    return (cleaned or "yt")[:max_len]


async def run_subprocess(cmd: list[str]) -> subprocess.CompletedProcess:
    return await asyncio.to_thread(
        subprocess.run,
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def cleanup_files(filepath: Path) -> None:
    try:
        if filepath.exists():
            filepath.unlink()
        base = filepath.with_suffix("")
        for ext in [".part", ".ytdl", ".tmp"]:
            temp = base.with_suffix(ext)
            if temp.exists():
                temp.unlink()
    except Exception as e:
        logger.warning("Ошибка удаления %s: %s", filepath, e)


async def download_audio(url: str) -> DownloadResult:
    async with download_semaphore:
        temp_filepath: Path | None = None
        final_filepath: Path | None = None
        try:
            logger.info("Загрузка %s", url)

            ydl_opts = {
                "format": "bestaudio/best",
                "quiet": True,
                "no_warnings": True,
                "extract_flat": False,
                "extractor_args": {
                    "youtube": {"player_client": ["android", "web"]}
                },
                "user_agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            }

            import yt_dlp

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = await asyncio.to_thread(ydl.extract_info, url, download=False)
                if not info:
                    raise Exception("Не удалось получить информацию о видео")
                title: str = info.get("title", "youtube_track")
                safe_title = sanitize_filename(title)
                unique_id = uuid.uuid4().hex[:8]
                ext: str = info.get("ext", "webm")

            temp_filename = f"{safe_title}_{unique_id}.{ext}"
            temp_filepath = DOWNLOAD_DIR / temp_filename

            ydl_opts_download = ydl_opts | {
                "outtmpl": str(DOWNLOAD_DIR / f"{safe_title}_{unique_id}.%(ext)s")
            }

            with yt_dlp.YoutubeDL(ydl_opts_download) as ydl_download:
                await asyncio.to_thread(ydl_download.download, [url])

            downloaded = list(DOWNLOAD_DIR.glob(f"{safe_title}_{unique_id}.*"))
            if not downloaded:
                raise Exception("Скачанный файл не найден")
            temp_filepath = downloaded[0]

            if not temp_filepath.exists() or temp_filepath.stat().st_size == 0:
                cleanup_files(temp_filepath)
                raise Exception("Скачанный файл пуст или отсутствует")

            final_filename = f"{safe_title}_{unique_id}.mp3"
            final_filepath = DOWNLOAD_DIR / final_filename

            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(temp_filepath),
                "-vn",
                "-ab",
                FFMPEG_BITRATE,
                "-ar",
                FFMPEG_SAMPLE_RATE,
                str(final_filepath),
            ]
            logger.info("Конвертация %s -> %s", temp_filepath.name, final_filepath.name)
            proc = await run_subprocess(ffmpeg_cmd)

            if proc.returncode != 0:
                stderr = proc.stderr.decode(errors="ignore")[:300]
                cleanup_files(temp_filepath)
                cleanup_files(final_filepath)
                raise Exception(f"Ошибка FFmpeg: {stderr}")

            if not final_filepath.exists() or final_filepath.stat().st_size == 0:
                cleanup_files(temp_filepath)
                cleanup_files(final_filepath)
                raise Exception("MP3 файл не создан или пуст")

            cleanup_files(temp_filepath)

            size_mb = final_filepath.stat().st_size / (1024 * 1024)
            logger.info("Готово: %s (%.1f MB)", final_filepath.name, size_mb)

            download_id = uuid.uuid4().hex
            async with registry_lock:
                download_registry[download_id] = final_filepath

            return DownloadResult(
                url=url,
                title=title,
                download_id=download_id,
                filename=final_filepath.name,
                file_size_mb=round(size_mb, 1),
            )

        except Exception as e:
            logger.error("Ошибка при загрузке %s: %s", url, e)
            if temp_filepath:
                cleanup_files(temp_filepath)
            if final_filepath:
                cleanup_files(final_filepath)
            return DownloadResult(
                url=url,
                title="",
                filename="",
                file_size_mb=0.0,
                error=str(e),
            )


@app.post("/download", response_model=list[DownloadResult])
async def download_endpoint(req: DownloadRequest):
    if req.type != "audio":
        raise HTTPException(
            status_code=400,
            detail="Поддерживается только тип 'audio' в этой версии",
        )

    try:
        check_ffmpeg()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    tasks = [download_audio(url) for url in req.urls]
    results = await asyncio.gather(*tasks)
    return results


@app.get("/download/{download_id}")
async def serve_file(download_id: str):
    async with registry_lock:
        file_path = download_registry.pop(download_id, None)

    if file_path is None or not file_path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден или уже был скачан")

    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="audio/mpeg",
        background=None,
    )


@app.on_event("shutdown")
async def cleanup_on_shutdown():
    async with registry_lock:
        for path in download_registry.values():
            cleanup_files(path)
        download_registry.clear()
    logger.info("Очистка завершена")


@app.get("/health")
async def health():
    return {"status": "ok", "ffmpeg_available": shutil.which("ffmpeg") is not None}


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )