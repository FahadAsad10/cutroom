FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN useradd --create-home --uid 10001 app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY cutroom ./cutroom
COPY examples ./examples
USER app
ENV PYTHONPATH=/app
WORKDIR /work
# docker run --rm -v "$PWD:/work" -e ANTHROPIC_API_KEY cutroom edit talk.mp4 --words talk.words.json "make it a 30s teaser" -o teaser.mp4
ENTRYPOINT ["python", "-m", "cutroom"]
CMD ["--help"]
