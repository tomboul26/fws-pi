#!/usr/bin/env python3
# compil et lancement sur qnap lancement  docker compose down && sudo docker compose up -d --build
# log : docker compose logs -f rtl433-forwarder
# ou : docker compose logs --tail 0 -f rtl433-forwarder pour repartir du moment de la commande
#
__version__ = '1.3'

import json
import os
import re
import socket
import subprocess
import sys
import time
import threading
import uuid
import urllib.request
import urllib.parse
from datetime import datetime, timezone

API_URL        = os.environ.get('API_URL',      '')
API_KEY        = os.environ.get('API_KEY',      '')
SEND_INTERVAL  = int(os.environ.get('SEND_INTERVAL', '300'))
SEND_DEBUG     = int(os.environ.get('SEND_DEBUG', '0'))
_DEBUG_FILE    = '/data/send_debug.txt'
_has_internet  = False
try:
    if os.path.exists(_DEBUG_FILE):
        SEND_DEBUG = int(open(_DEBUG_FILE).read().strip())
except Exception:
    pass
SENSORS_FILE   = '/data/sensors.json'
PI_CONFIG_FILE = '/pi-data/config.json'

def resolve_forwarder_id():
    env_id = os.environ.get('FORWARDER_ID', '')
    if env_id:
        return env_id
    # Persist a random ID in sensors.json under '_id'
    try:
        if os.path.exists(SENSORS_FILE):
            with open(SENSORS_FILE, 'r') as f:
                data = json.load(f)
            if data.get('_id'):
                return data['_id']
    except Exception:
        pass
    new_id = 'radio-' + uuid.uuid4().hex[:8]
    try:
        os.makedirs(os.path.dirname(SENSORS_FILE), exist_ok=True)
        with open(SENSORS_FILE, 'w') as f:
            json.dump({'_id': new_id, '_user': 0, 'sensors': []}, f)
    except Exception:
        pass
    return new_id

FORWARDER_ID = resolve_forwarder_id()

def load_pi_user():
    try:
        with open(PI_CONFIG_FILE) as f:
            return int(json.load(f).get('_user', 0))
    except Exception:
        return 0

def api_key():
    """Clé API du compte : variable d'environnement (ancienne installation), sinon reçue par le
    pi-manager à l'association (/pi-data/config.json) — plus de secret dans setup.sh."""
    if API_KEY:
        return API_KEY
    try:
        with open(PI_CONFIG_FILE) as f:
            return json.load(f).get('apiKey', '') or ''
    except Exception:
        return ''

def get_network_info():
    """Retourne (ssid, ip) selon l'interface du réseau par défaut."""
    try:
        with open('/proc/net/route') as f:
            for line in f.readlines()[1:]:
                parts = line.strip().split()
                if len(parts) > 1 and parts[1] == '00000000':
                    iface = parts[0]
                    break
            else:
                return 'ethernet', ''
        ip = ''
        try:
            r = subprocess.run(['ip', '-4', 'addr', 'show', iface], capture_output=True, text=True, timeout=3)
            for line in r.stdout.splitlines():
                line = line.strip()
                if line.startswith('inet '):
                    ip = line.split()[1].split('/')[0]
                    break
        except Exception:
            pass
        if os.path.exists(f'/sys/class/net/{iface}/wireless'):
            try:
                r = subprocess.run(['iwgetid', iface, '--raw'], capture_output=True, text=True, timeout=3)
                return r.stdout.strip() or 'wifi', ip
            except Exception:
                return 'wifi', ip
        return 'ethernet', ip
    except Exception:
        return 'ethernet', ''

# ──────────────────────────────────────────────────────────────────────────────

buffer = {}
lock   = threading.Lock()


# ─── sensors.json ─────────────────────────────────────────────────────────────

def load_sensors():
    if os.path.exists(SENSORS_FILE):
        try:
            with open(SENSORS_FILE, 'r') as f:
                return json.load(f)
        except Exception:
            pass
    return {'_id': FORWARDER_ID, '_user': 0, 'sensors': []}

def save_sensors(sd):
    if not sd.get('_id'):
        sd['_id'] = FORWARDER_ID
    os.makedirs(os.path.dirname(SENSORS_FILE), exist_ok=True)
    with open(SENSORS_FILE, 'w') as f:
        json.dump(sd, f, indent=2, ensure_ascii=False)

def get_sensor(sd, key):
    for s in sd['sensors']:
        if s['key'] == key:
            return s
    return None

def upsert_sensor(sd, key, model, channel, temp, hum, sensor_id=None):
    s = get_sensor(sd, key)
    if s:
        s['last_temp'] = temp
        if hum is not None:
            s['last_hum'] = hum
        if sensor_id is not None and 'sensor_id' not in s:
            s['sensor_id'] = sensor_id
    else:
        sd['sensors'].append({
            'key':       key,
            'model':     model,
            'channel':   channel,
            'valid':     'pending',
            'date':      datetime.now(timezone.utc).isoformat(),
            'last_temp': temp,
            'last_hum':  hum,
            'sensor_id': sensor_id,
        })
    save_sensors(sd)
    return get_sensor(sd, key)

def set_valid(sd, key, valid):
    s = get_sensor(sd, key)
    if s:
        s['valid'] = valid
        s['date']  = datetime.now(timezone.utc).isoformat()
    save_sensors(sd)

def sensor_age_hours(s):
    try:
        d = datetime.fromisoformat(s['date'])
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - d).total_seconds() / 3600
    except Exception:
        return 999


# ─── HTTP ─────────────────────────────────────────────────────────────────────

def post(params):
    data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(API_URL, data, timeout=10) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        print(f"[{time.strftime('%H:%M:%S')}] ERREUR  HTTP : {e}", flush=True)
        return None


# ─── Appels forwarder ─────────────────────────────────────────────────────────

def forwarder_setup(sd):
    global SEND_INTERVAL, SEND_DEBUG, _has_internet
    pending = [s for s in sd.get('sensors', []) if s.get('valid') == 'pending']
    pending_batch = []
    for s in pending:
        rawdata = f"T={s['last_temp']}"
        if s.get('last_hum') is not None:
            rawdata += f" H={s['last_hum']}"
        pending_batch.append({'key': s['key'], 'model': s['model'], 'rawdata': rawdata})
    ssid, ip = get_network_info()
    params = {
        'type':     'central_radio',
        'infoType': 'central radio',
        'id':       FORWARDER_ID,
        'name':     'RTL433 Forwarder',
        'apiKey':   api_key(),
        'action':   'setup',
        'ssid':     ssid,
        'ip':       ip,
    }
    validated_batch = []
    for s in sd.get('sensors', []):
        if s.get('valid') != 'validé':
            continue
        entry = {
            'key':   s['key'],
            'model': s['model'],
            'tempC': s['last_temp'],
            'hum':   s.get('last_hum'),
            'ch':    s.get('channel', 0),
        }
        sid = s.get('sensor_id')
        if isinstance(sid, int):
            entry['rfKey'] = f"rf{sid & 0xFFFF:04X}"
        validated_batch.append(entry)
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    params['pendingSensors']   = json.dumps(pending_batch,   ensure_ascii=False)
    params['validatedSensors'] = json.dumps(validated_batch, ensure_ascii=False)
    r = post(params)
    if not r or r.get('action') not in ('ok', 'cloud'):
        _has_internet = False
        debug(f"[{time.strftime('%H:%M:%S')}] Setup   : échec ({r})", flush=True)
        return sd
    _has_internet = True
    if r.get('timeSleep'):
        SEND_INTERVAL = int(r['timeSleep'])
    if r.get('debug') is not None:
        SEND_DEBUG = int(r['debug'])
        try:
            with open(_DEBUG_FILE, 'w') as f:
                f.write(str(SEND_DEBUG))
        except Exception:
            pass
    validated  = r.get('validated', [])
    rejected   = r.get('rejected',  [])
    pending_ks = [s['key'] for s in r.get('pendingSensors', [])]
    nv = sum(1 for s in sd.get('sensors', []) if s.get('valid') == 'validé')
    np = sum(1 for s in sd.get('sensors', []) if s.get('valid') == 'pending')
    nr = sum(1 for s in sd.get('sensors', []) if s.get('valid') == 'refusé')
    debug(f"[{time.strftime('%H:%M:%S')}] Setup   : OK  _user={u}  interval={SEND_INTERVAL}s  debug={SEND_DEBUG}  "
          f"local={nv}v/{np}p/{nr}r  cloud→validated={validated}  rejected={rejected}  pending={pending_ks}", flush=True)
    for key in validated:
        set_valid(sd, key, 'validé')
        debug(f"[{time.strftime('%H:%M:%S')}] Validé  : {key}", flush=True)
    for key in rejected:
        set_valid(sd, key, 'refusé')
        debug(f"[{time.strftime('%H:%M:%S')}] Refusé  : {key}", flush=True)
    save_sensors(sd)
    return sd

def send_validation_batch(sd, pending_list):
    batch = []
    for s in pending_list:
        rawdata = f"T={s['last_temp']}"
        if s.get('last_hum') is not None:
            rawdata += f" H={s['last_hum']}"
        batch.append({'key': s['key'], 'model': s['model'], 'rawdata': rawdata})
    params = {
        'type':     'central_radio',
        'infoType': 'central radio',
        'id':       FORWARDER_ID,
        'apiKey':   api_key(),
        'valid':    '1',
        'sensors':  json.dumps(batch, ensure_ascii=False),
    }
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    r = post(params)
    if r and r.get('action') in ('ok', 'cloud'):
        now = datetime.now(timezone.utc).isoformat()
        for s in pending_list:
            s['date'] = now
        save_sensors(sd)
        debug(f"[{time.strftime('%H:%M:%S')}] Validation batch envoyée : {len(batch)} capteur(s)", flush=True)

def send_sensor_data(sd, key, v):
    temp = v.get('temperature')
    hum  = v.get('humidity')
    params = {
        'type':        key,
        'infoType':    'capteur radio',
        'id':          key,
        'name':        v.get('model', key),
        'temperature': str(temp),
        'online':      str(int(bool(v.get('battery_ok', 1)))),
        'action':      'datasend',
    }
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    else:
        params['apiKey'] = api_key()
    if hum is not None:
        params['humidite'] = str(hum)
    r = post(params)
    if r:
        debug(f"[{time.strftime('%H:%M:%S')}] Envoyé  : {key}  T={temp}  H={hum}", flush=True)
    else:
        debug(f"[{time.strftime('%H:%M:%S')}] Echec   : {key}", flush=True)


# ─── Boucle d'envoi ───────────────────────────────────────────────────────────

def _do_send_cycle(readings):
    """Exécute un cycle : setup + traitement des lectures."""
    if readings:
        debug(f"[{time.strftime('%H:%M:%S')}] Cycle   : {len(readings)} lecture(s) — {list(readings.keys())}", flush=True)
    sd = load_sensors()
    if not load_pi_user():
        if os.path.exists(PI_CONFIG_FILE):
            debug(f"[{time.strftime('%H:%M:%S')}] {PI_CONFIG_FILE} présent mais _user=0 — en attente du pi-manager", flush=True)
        else:
            debug(f"[{time.strftime('%H:%M:%S')}] {PI_CONFIG_FILE} absent — volume pi-data manquant ?", flush=True)
        return
    sd = forwarder_setup(sd)

    to_validate = []
    for key, v in readings.items():
        temp = v.get('temperature')
        if temp is None:
            continue
        sensor_id = v.get('id') if isinstance(v.get('id'), int) else None
        s = upsert_sensor(sd, key, v.get('model', 'inconnu'), v.get('channel', 0), temp, v.get('humidity'), sensor_id)
        if s['valid'] == 'validé':
            send_sensor_data(sd, key, v)
        elif s['valid'] == 'pending':
            age = sensor_age_hours(s)
            if age < 0.02 or age > 24:
                to_validate.append(s)

    if to_validate:
        send_validation_batch(sd, to_validate)


def send():
    # Setup immédiat au démarrage (buffer vide, juste pour enregistrer le device)
    _do_send_cycle({})
    while True:
        time.sleep(SEND_INTERVAL)
        with lock:
            readings = dict(buffer)
            buffer.clear()
        _do_send_cycle(readings)

def debug(msg, flush=True):
    print(msg, flush=flush)
    if SEND_DEBUG != 1 or not _has_internet:
        return
    params = {
        'sdebug':   msg,
        'id':       FORWARDER_ID,
        'apiKey':   api_key(),
        'action':   'sdebug',
    }
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    post(params)
    
threading.Thread(target=send, daemon=True).start()

debug(f"[rtl433-forwarder] URL={API_URL}  INTERVAL={SEND_INTERVAL}s  ID={FORWARDER_ID} DEBUG={SEND_DEBUG}", flush=True)
u0 = load_pi_user()
if u0:
    debug(f"[rtl433-forwarder] _user={u0} — démarrage immédiat", flush=True)
elif os.path.exists(PI_CONFIG_FILE):
    debug(f"[rtl433-forwarder] {PI_CONFIG_FILE} présent mais _user=0 — en attente du pi-manager", flush=True)
else:
    debug(f"[rtl433-forwarder] {PI_CONFIG_FILE} absent — volume pi-data manquant ?", flush=True)
debug(f"[rtl433-forwarder] En écoute sur stdin...", flush=True)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        v = json.loads(line)
    except json.JSONDecodeError:
        debug(f"[rtl_433] {line}", flush=True)
        continue

    model   = v.get('model', 'inconnu')
    channel = v.get('channel', 0)
    key     = re.sub(r'[^a-zA-Z0-9_\-]', '_', f"{model}-{channel}")

    if 'temperature_C' in v:
        v['temperature'] = round(float(v['temperature_C']), 1)
    elif 'temperature_F' in v:
        v['temperature'] = round((float(v['temperature_F']) - 32) * 5 / 9, 1)

    if v.get('temperature') is None:
        continue

    v['model']   = model
    v['channel'] = channel

    with lock:
        buffer[key] = v
        # debug(f"[{time.strftime('%H:%M:%S')}] Reçu   : {key}  T={v['temperature']}  H={v.get('humidity')}  id={v.get('id','?')}  ch={channel}", flush=True)
