FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fontconfig && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ADD https://github.com/google/fonts/raw/main/ofl/padauk/Padauk-Regular.ttf /app/fonts/Padauk-Regular.ttf
COPY app.py .
ENV FONTS_DIR=/app/fonts FONT_NAME=Padauk X264_PRESET=ultrafast
CMD uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --timeout-keep-alive 900
