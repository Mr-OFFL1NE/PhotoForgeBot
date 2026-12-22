FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt && mkdir data storage && chown nobody data storage
COPY bot/ bot/
COPY prompts.json .
COPY samples/ samples/
COPY assets/ assets/
USER nobody
CMD ["python","-m","bot.main"]
