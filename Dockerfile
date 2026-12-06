FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md requirements.txt ./
COPY citebot ./citebot
COPY server.json ./server.json

RUN pip install --no-cache-dir .

ENV X402_MODE=demo \
    CITE_HTTP_HOST=0.0.0.0 \
    CITE_HTTP_PORT=8080

EXPOSE 8080

CMD ["python", "-m", "citebot.api"]
