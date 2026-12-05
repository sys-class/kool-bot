# Digest закрепляет базовый образ, обновления Debian ставятся при сборке.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

RUN apt-get update \
    && apt-get upgrade -y --with-new-pkgs \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --shell /bin/bash bot

WORKDIR /app

COPY requirements.txt ./
# pip в рантайме не нужен, а его вендоренные msgpack/urllib3/setuptools
# trivy ловит как HIGH — сносим после установки зависимостей
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
    && pip uninstall -y pip

COPY . .

# каталог состояния (сюда монтируется volume), владелец — пользователь bot
RUN mkdir -p /app/data && chown -R bot:bot /app

USER bot

# реальный healthcheck вместо грепа логов: проверяет свежесть heartbeat-файла,
# который пишет живой процесс бота (см. services/health.py)
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "healthcheck.py"]

CMD ["python", "bot.py"]
