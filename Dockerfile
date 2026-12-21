FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir aiogram==3.34.0 httpx==0.28.1 Pillow==12.2.0 aiosqlite==0.22.1 pydantic-settings==2.15.0 && mkdir data storage && chown nobody data storage
COPY bot/ bot/
COPY prompts.json .
COPY samples/ samples/
USER nobody
CMD ["python","-m","bot.main"]
