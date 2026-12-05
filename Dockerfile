FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY web web
COPY scripts scripts
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOCLEDGER_DATA=/data PORT=8000
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 ledger && useradd -r -u 10001 -g ledger ledger \
    && install -d -o ledger -g ledger /data
WORKDIR /srv/docledger
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY --from=frontend /build/dist dist
USER ledger
EXPOSE 8000
VOLUME ["/data"]
CMD ["python", "-m", "app.server"]
