import os, re, shutil, subprocess, tempfile
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

API_KEY = os.environ.get("API_KEY", "")
FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"
FONTS_DIR = os.environ.get("FONTS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"))
FONT_NAME = os.environ.get("FONT_NAME", "Padauk")
PRESET = os.environ.get("X264_PRESET", "veryfast")
CRF = os.environ.get("X264_CRF", "24")
THREADS = os.environ.get("FFMPEG_THREADS", "2")
app = FastAPI()

def escape_ff_arg(val: str) -> str:
    return (
        val.replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(",", "\\,")
    )

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise HTTPException(500, f"ffmpeg failed: {p.stderr[-1500:]}")

def duration_seconds(path):
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", p.stderr)
    if not m:
        return None
    return max(1.0, int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]))

def build_filter(band: float, srt_path: str | None) -> str:
    band_h = f"trunc(ih*{band}/2)*2"
    vf = (
        f"[0:v]split[base][strip];"
        f"[strip]crop=iw:{band_h}:0:ih-{band_h},boxblur=luma_radius=20:luma_power=3[blurred];"
        f"[base][blurred]overlay=0:H-h"
    )
    if srt_path:
        style = (
            f"FontName={escape_ff_arg(FONT_NAME)},FontSize=20,PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=18"
        )
        vf += (
            f",subtitles=filename='{escape_ff_arg(srt_path)}':"
            f"fontsdir='{escape_ff_arg(FONTS_DIR)}':charenc=UTF-8:force_style='{style}'"
        )
    return vf + "[v]"

def encode(src: str, dst: str, vf: str, video_args: list[str]):
    run([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-threads", THREADS,
        "-i", src,
        "-filter_complex", vf,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", PRESET, "-threads", THREADS, *video_args,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart",
        dst,
    ])

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/burn")
async def burn(
    video: UploadFile = File(...),
    srt: str = Form(""),
    blur_band: float = Form(0.20),
    max_mb: float = Form(48),
    x_api_key: str = Header(""),
):
    if not API_KEY or x_api_key != API_KEY:
        raise HTTPException(401, "invalid API key")
    band = min(max(blur_band, 0.05), 0.5)
    work = tempfile.mkdtemp()
    try:
        src = os.path.join(work, "in.mp4")
        with open(src, "wb") as f:
            shutil.copyfileobj(video.file, f)

        srt_path = None
        if srt and "-->" in srt:
            srt_path = os.path.join(work, "subs.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(srt.strip() + "\n")

        vf = build_filter(band, srt_path)
        out = os.path.join(work, "out.mp4")
        limit = max_mb * 1024 * 1024

        # Estimate target bitrate upfront if input is already larger than limit
        in_size = os.path.getsize(src)
        dur = duration_seconds(src)
        if dur and in_size > limit * 0.95:
            target_total_kbps = int((limit * 8 * 0.90) / dur / 1000)
            v_kbps = target_total_kbps - 96
            if v_kbps < 150:
                raise HTTPException(413, "video too long to fit the size cap")
            encode(src, out, vf, ["-b:v", f"{v_kbps}k", "-maxrate", f"{v_kbps}k", "-bufsize", f"{v_kbps * 2}k"])
        else:
            encode(src, out, vf, ["-crf", CRF])
            if os.path.getsize(out) > limit:
                if not dur:
                    raise HTTPException(413, "output exceeded size cap and duration could not be determined")
                v_kbps = int((limit * 8 * 0.90) / dur / 1000) - 96
                if v_kbps < 150:
                    raise HTTPException(413, "video too long to fit the size cap")
                encode(src, out, vf, ["-b:v", f"{v_kbps}k", "-maxrate", f"{v_kbps}k", "-bufsize", f"{v_kbps * 2}k"])

        safe_base = re.sub(r"[^\w\-]+", "_", os.path.splitext(video.filename or "video")[0]).strip("_") or "video"
        name = f"{safe_base}_mm.mp4"
        return FileResponse(
            out,
            media_type="video/mp4",
            filename=name,
            background=BackgroundTask(shutil.rmtree, work, ignore_errors=True),
        )
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
