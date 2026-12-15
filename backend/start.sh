#!/bin/sh
# --no-proxy-headers：不讓 uvicorn 用 X-Forwarded-For 改寫連線來源位址。
# 客戶端 IP 只由 app/main.py 的 _client_ip 依 CLIENT_IP_HEADER 判定。
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1 --log-level info --no-proxy-headers
