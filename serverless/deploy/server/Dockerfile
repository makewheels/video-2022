FROM python:3.13-slim

ARG PIP_INDEX_URL=https://pypi.org/simple
WORKDIR /app
COPY serverless/src ./src

RUN pip install --no-cache-dir -i "$PIP_INDEX_URL" \
    "pymongo>=4.11,<5" \
    "fastapi>=0.115,<1" \
    "uvicorn>=0.34,<1" \
    "boto3>=1.35,<2" \
    "bcrypt>=4.1,<5"

ENV PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

EXPOSE 5023

CMD ["uvicorn", "video_serverless.asgi_backend:app", "--host", "0.0.0.0", "--port", "5023", "--workers", "1"]