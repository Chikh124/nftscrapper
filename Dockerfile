# ponytail: untested locally (no Docker on the dev Mac). Chromium is only used by the nftcalendar.io source
# to refresh its Cloudflare cookie; everything else is stdlib HTTP.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends chromium && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir playwright==1.65.2
WORKDIR /app
COPY nftscraper nftscraper
ENV PYTHONUNBUFFERED=1 DB_PATH=/app/data/mints.db CHROME_PATH=/usr/bin/chromium
CMD ["python", "-m", "nftscraper"]
