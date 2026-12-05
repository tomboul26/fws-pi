FROM python:3.11-slim
RUN apt-get update && apt-get install -y iproute2 wireless-tools && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir tinytuya colorama requests pyaes
WORKDIR /app
ENTRYPOINT ["python3", "-u", "/app/forwarder.py"]
