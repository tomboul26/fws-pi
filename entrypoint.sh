#!/bin/sh
rtl_433 -M time:unix:utc -F json | python3 -u /app/forwarder.py
