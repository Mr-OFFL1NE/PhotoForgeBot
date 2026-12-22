FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir data storage && chown nobody data storage
COPY bot/ bot/
COPY config/ config/
COPY samples/ samples/
COPY assets/ assets/
USER nobody
CMD ["python","-m","bot.main"]
