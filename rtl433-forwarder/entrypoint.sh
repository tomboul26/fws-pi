#!/bin/sh
rtl_433 -M time:unix:utc -F json 2>&1 | tee -a /log/log_433.json | python3 -u /app/forwarder.py
