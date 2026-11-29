import os, re, shutil, subprocess, tempfile
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

API_KEY = os.environ.get("API_KEY", "")
FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"
FONTS_DIR = os.environ.get("FONTS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"))
FONT_NAME = os.environ.get("FONT_NAME", "Padauk")
PRESET = os.environ.get("X264_PRESET", "veryfast")
app = FastAPI()

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise HTTPException(500, f"ffmpeg failed: {p.stderr[-1500:]}")

def duration_seconds(path):
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", p.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None

def build_filter(band, srt_path):
    band_h = f"trunc(ih*{band}/2)*2"
    vf = (f"[0:v]split[base][strip];"
          f"[strip]crop=iw:{band_h}:0:ih-{band_h},boxblur=luma_radius=20:luma_power=3[blurred];"
          f"[base][blurred]overlay=0:H-h")
    if srt_path:
        style = (f"FontName={FONT_NAME},FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                 "BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=18")
        vf += f",subtitles=filename='{srt_path}':fontsdir='{FONTS_DIR}':charenc=UTF-8:force_style='{style}'"
    return vf + "[v]"

def encode(src, dst, vf, video_args):
    run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
         "-filter_complex", vf, "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-preset", PRESET, *video_args, "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", dst])

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/burn")
async def burn(video: UploadFile = File(...), srt: str = Form(""), blur_band: float = Form(0.20),
               max_mb: float = Form(48), x_api_key: str = Header("")):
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
        encode(src, out, vf, ["-crf", "23"])
        limit = max_mb * 1024 * 1024
        if os.path.getsize(out) > limit:
            kbps = int((limit * 8 * 0.92) / (duration_seconds(src) or 1) / 1000) - 96
            if kbps < 150:
                raise HTTPException(413, "video too long to fit the size cap")
            encode(src, out, vf, ["-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k"])
        name = os.path.splitext(video.filename or "video")[0] + "_mm.mp4"
        return FileResponse(out, media_type="video/mp4", filename=name,
                            background=BackgroundTask(shutil.rmtree, work, ignore_errors=True))
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise

