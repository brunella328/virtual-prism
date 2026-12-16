FROM python:3.11-slim

# Install curl for HEALTHCHECK
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 基底映像自帶的 pip 24.0／setuptools 79.0.1 有已知漏洞，先升級並釘版本（#639）
RUN pip install --no-cache-dir --upgrade pip==26.3.1 setuptools==84.2.1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x start.sh

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -f http://localhost:${PORT:-8000}/health || exit 1

# --workers 1: APScheduler requires single process
CMD ["./start.sh"]
