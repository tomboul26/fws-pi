FROM hertzg/rtl_433:latest
RUN apk add --no-cache python3
COPY forwarder.py /app/forwarder.py
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
