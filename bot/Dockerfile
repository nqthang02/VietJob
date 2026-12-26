FROM python:3.12.7-slim

WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && useradd --create-home --uid 1000 bot

COPY --chown=bot:bot . /app/bot
USER bot

CMD ["python", "-m", "bot"]
