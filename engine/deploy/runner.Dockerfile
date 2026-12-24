# Image that runs submitted bots. Bots get Python 3.12, numpy and pokerkit; nothing else.
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.* pokerkit==0.7.9
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /bot
