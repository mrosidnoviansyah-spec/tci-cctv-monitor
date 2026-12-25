FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Jakarta \
    HOST=0.0.0.0 \
    PORT=8787 \
    TCI_DATA_DIR=/app/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates libmagic1 \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py checkers.py database.py email_reporter.py neonize_wa.py report_formatter.py whatsapp_sender.py branch_agent.py ./
COPY static/ ./static/

RUN mkdir -p /app/data

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; p=os.environ.get('PORT','8787'); urllib.request.urlopen(f'http://127.0.0.1:{p}/health', timeout=4)" || exit 1

CMD ["python", "app.py"]
