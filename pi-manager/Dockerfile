FROM python:3.11-slim
RUN apt-get update && apt-get install -y \
    network-manager \
    wireless-tools \
    iproute2 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENTRYPOINT ["python3", "-u", "/app/pi-manager.py"]
