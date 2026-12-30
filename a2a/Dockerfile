# リポジトリの直下で docker build -f a2a/Dockerfile . を実行する
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /bin/uv
WORKDIR /srv
COPY a2a/server/requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt
COPY app app
COPY a2a/server server
RUN useradd --create-home app
USER app
CMD ["sh", "-c", "exec uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
