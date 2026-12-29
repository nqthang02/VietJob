# Build từ thư mục gốc của repo, vì web dùng chung phần hiểu từ khóa với bot (bot/text, roles, search)
FROM python:3.12.7-slim

WORKDIR /app
COPY web/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && useradd --create-home --uid 1000 web

COPY --chown=web:web bot/__init__.py bot/text.py bot/roles.py bot/search.py /app/bot/
COPY --chown=web:web web /app/web
USER web

CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8090", "--no-server-header"]
