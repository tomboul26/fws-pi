#!/usr/bin/env python3
import json
import os
import sys
import time
import threading
import urllib.request
import urllib.parse

API_URL       = os.environ.get('API_URL',       '')
API_TOKEN     = os.environ.get('API_TOKEN',     '')
SEND_INTERVAL = int(os.environ.get('SEND_INTERVAL', '300'))
API_USER      = os.environ.get('API_USER',      '')

buffer = {}
lock   = threading.Lock()


def send():
    while True:
        time.sleep(SEND_INTERVAL)
        with lock:
            readings = dict(buffer)
            buffer.clear()
        for key, v in readings.items():
            temp = v.get('temperature')
            if temp is None:
                continue
            params = {
                'type':        'radio',
                'infoType':    'radio',
                'id':          key,
                'name':        v.get('model', key),
                'temperature': str(temp),
                'online':      str(int(bool(v.get('battery_ok', 1)))),
                'token':       API_TOKEN,
            }
            if API_USER:
                params['user'] = API_USER
            hum = v.get('humidity')
            if hum is not None:
                params['humidite'] = str(hum)
            try:
                data = urllib.parse.urlencode(params).encode()
                with urllib.request.urlopen(API_URL, data, timeout=10) as resp:
                    body = resp.read().decode('utf-8')
                    print(f"[{time.strftime('%H:%M:%S')}] Envoyé  : {key}  T={temp}  H={hum}  -> {resp.status} {body[:300]}", flush=True)
            except Exception as e:
                print(f"[{time.strftime('%H:%M:%S')}] ERREUR  : {key} — {e}", flush=True)


threading.Thread(target=send, daemon=True).start()

print(f"[rtl433-forwarder] API_URL={API_URL}  SEND_INTERVAL={SEND_INTERVAL}s  USER={API_USER or '(none)'}", flush=True)
print(f"[rtl433-forwarder] En écoute sur stdin...", flush=True)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        v = json.loads(line)
    except json.JSONDecodeError:
        print(f"[rtl_433] {line}", flush=True)
        continue

    model   = v.get('model', 'inconnu')
    channel = v.get('channel', 0)
    key     = f"{model}-{channel}"

    if 'temperature_C' in v:
        v['temperature'] = round(float(v['temperature_C']), 1)
    elif 'temperature_F' in v:
        v['temperature'] = round((float(v['temperature_F']) - 32) * 5 / 9, 1)

    temp = v.get('temperature')
    hum  = v.get('humidity')

    if temp is None:
        # Capteur sans température : ignoré silencieusement
        continue

    with lock:
        buffer[key] = v
    print(f"[{time.strftime('%H:%M:%S')}] Reçu   : {key}  T={temp}  H={hum}", flush=True)
