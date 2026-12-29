FROM denoland/deno:bin AS deno

# Distribution ffmpeg is too old to read YouTube's streams above 1080p.
FROM mwader/static-ffmpeg:8.1 AS ffmpeg

FROM python:3.12-slim
COPY --from=ffmpeg /ffmpeg /ffprobe /usr/local/bin/
# yt-dlp needs a JavaScript runtime for YouTube.
COPY --from=deno /deno /usr/local/bin/deno
WORKDIR /srv
COPY server/requirements.txt server/
RUN pip install --no-cache-dir -r server/requirements.txt
COPY server/app server/app
COPY web web
RUN useradd -m app
USER app
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --app-dir server --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
