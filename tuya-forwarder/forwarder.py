#
# commande pour recomposer la liste des prises tuya : docker compose run --rm tuya-forwarder --refresh
# puis : docker compose restart
#
# Lecture d'état : local LAN en priorité (bypass cache Tuya cloud), fallback cloud si injoignable.

__version__ = '1.7'

import concurrent.futures
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.parse
import tinytuya

API_URL        = os.environ.get('API_URL', 'https://fws.tomboul.com/connect.php')
API_TOKEN      = os.environ.get('API_TOKEN', '')
SEND_INTERVAL  = int(os.environ.get('SEND_INTERVAL', '60'))
SEND_DEBUG     = int(os.environ.get('SEND_DEBUG', '0'))
DEVICES_FILE   = os.environ.get('DEVICES_FILE', '/data/devices.json')
STATE_FILE     = '/data/state.json'
PI_CONFIG_FILE = '/pi-data/config.json'
TUYA_API_KEY   = os.environ.get('TUYA_API_KEY', '')
TUYA_API_SECRET= os.environ.get('TUYA_API_SECRET', '')
TUYA_REGION    = os.environ.get('TUYA_REGION', 'eu')
# LOCAL_POLL : auto (défaut) = local abandonné pour une prise après LOCAL_FAIL_MAX échecs, retesté toutes les LOCAL_RETRY_H heures
#              0 = cloud uniquement   1 = toujours tenter le local
LOCAL_POLL     = os.environ.get('LOCAL_POLL', 'auto')
LOCAL_FAIL_MAX = int(os.environ.get('LOCAL_FAIL_MAX', '3'))
LOCAL_RETRY_H  = float(os.environ.get('LOCAL_RETRY_H', '24'))
LOCAL_FILE     = '/data/local_poll.json'

_DEBUG_FILE    = '/data/send_debug.txt'
_has_internet  = False
try:
    if os.path.exists(_DEBUG_FILE):
        SEND_DEBUG = int(open(_DEBUG_FILE).read().strip())
except Exception:
    pass

import uuid as _uuid

def resolve_forwarder_id():
    env_id = os.environ.get('FORWARDER_ID', '')
    if env_id:
        return env_id
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE) as f:
                d = json.load(f)
            if d.get('_id'):
                return d['_id']
    except Exception:
        pass
    new_id = 'tuya-' + _uuid.uuid4().hex[:8]
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, 'w') as f:
            json.dump({'_id': new_id, '_user': 0}, f)
    except Exception:
        pass
    return new_id

FORWARDER_ID = resolve_forwarder_id()


def load_state():
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE) as f:
                return json.load(f)
    except Exception:
        pass
    return {'_id': FORWARDER_ID, '_user': 0}

def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f)

def load_pi_user():
    try:
        with open(PI_CONFIG_FILE) as f:
            return int(json.load(f).get('_user', 0))
    except Exception:
        return 0


def load_pi_config():
    try:
        with open(PI_CONFIG_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def auth_params(params):
    """Identification auprès de FWS : clé API du compte (reçue par le pi-manager à l'association),
    sinon ancien jeton global API_TOKEN (installations d'avant 1.6)."""
    key = load_pi_config().get('apiKey')
    if key:
        params['apiKey'] = key
    else:
        params['token'] = API_TOKEN
    return params


# Compte Tuya Cloud : variables d'environnement (ancienne installation), sinon reçu de FWS
# (saisi par le responsable du foyer, transmis seulement à une passerelle identifiée par la clé API)
CLOUD_FILE = '/data/tuya_cloud.json'

def tuya_creds():
    if TUYA_API_KEY and TUYA_API_SECRET:
        return {'key': TUYA_API_KEY, 'secret': TUYA_API_SECRET, 'region': TUYA_REGION}
    try:
        with open(CLOUD_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

_cloud_changed = False

def save_tuya_creds(creds):
    """Compte Tuya reçu de FWS : mémorisé ; True s'il a changé (la connexion cloud est alors refaite)."""
    global _cloud_changed
    if TUYA_API_KEY and TUYA_API_SECRET:
        return False            # l'environnement reste prioritaire
    if not isinstance(creds, dict) or not creds.get('key') or not creds.get('secret'):
        return False
    new = {'key': creds['key'], 'secret': creds['secret'], 'region': creds.get('region') or 'eu'}
    if new == tuya_creds():
        return False
    try:
        os.makedirs(os.path.dirname(CLOUD_FILE), exist_ok=True)
        with open(CLOUD_FILE, 'w') as f:
            json.dump(new, f)
    except Exception:
        pass
    _cloud_changed = True
    return True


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


def load_devices():
    with open(DEVICES_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)


def init_cloud(first_id=''):
    c = tuya_creds()
    cloud = tinytuya.Cloud(
        # codes FWS → tinytuya (we = Europe de l'Ouest, ue = US Est)
        apiRegion={'we': 'eu-w', 'ue': 'us-e'}.get(c.get('region') or 'eu', c.get('region') or 'eu'),
        apiKey=c.get('key', ''),
        apiSecret=c.get('secret', ''),
        apiDeviceID=first_id
    )
    return cloud


def _get_local_subnet():
    try:
        with open('/proc/net/route') as f:
            for line in f.readlines()[1:]:
                parts = line.strip().split()
                if len(parts) > 2 and parts[1] == '00000000':
                    gw = bytes.fromhex(parts[2])[::-1]
                    return '.'.join(str(b) for b in gw[:3])
    except Exception:
        pass
    return '192.168.0'

def _tcp_scan_tuya(subnet):
    """Scan TCP ports 6668/6667 sur le subnet, retourne les IPs ouvertes."""
    def probe(i):
        ip = f"{subnet}.{i}"
        for port in (6668, 6667):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.5)
                ok = s.connect_ex((ip, port)) == 0
                s.close()
                if ok:
                    return ip
            except Exception:
                pass
        return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        return [ip for ip in ex.map(probe, range(1, 255)) if ip]


def refresh_devices():
    print("Récupération des devices depuis Tuya cloud...", flush=True)
    cloud = init_cloud()
    if cloud.error:
        print(f"Erreur init cloud: {cloud.error}", flush=True)
        sys.exit(1)

    data = cloud.getdevices(True)
    if 'result' not in data:
        print(f"Erreur getdevices: {data}", flush=True)
        sys.exit(1)

    devices = data['result']
    for dev in devices:
        dev['wan_ip'] = dev.get('ip', '')     # IP publique de la maison vue par Tuya (filtrage projet partagé)

    print("Scan LAN UDP broadcast...", flush=True)
    merged = 0
    try:
        lan = tinytuya.deviceScan(verbose=False, maxretry=8, color=False)
        for dev in devices:
            if dev['id'] in lan:
                dev['ip'] = lan[dev['id']]['ip']
                if not dev.get('version'):
                    dev['version'] = lan[dev['id']].get('version', '3.3')
                merged += 1
        print(f"UDP : {merged}/{len(devices)} trouvée(s)", flush=True)
    except Exception as e:
        print(f"UDP scan échoué : {e}", flush=True)

    unmatched = [d for d in devices if not d.get('ip') or d['ip'].startswith('82.')]
    if unmatched:
        subnet = _get_local_subnet()
        subnets = [subnet] if subnet == '192.168.1' else [subnet, '192.168.1' if subnet.startswith('192.168.0') else '192.168.0']
        open_ips = []
        for sn in subnets:
            print(f"Scan TCP port 6668/6667 sur {sn}.0/24...", flush=True)
            found = _tcp_scan_tuya(sn)
            print(f"{len(found)} IP(s) trouvée(s) sur {sn} : {found}", flush=True)
            open_ips += found
        for ip in open_ips:
            for dev in unmatched[:]:
                try:
                    key = dev.get('local_key', dev.get('key', ''))
                    d = tinytuya.Device(dev_id=dev['id'], address=ip, local_key=key,
                                       version=float(dev.get('version', 3.3)))
                    d.set_socketTimeout(2)
                    st = d.status()
                    if st and 'dps' in st:
                        dev['ip'] = ip
                        merged += 1
                        unmatched.remove(dev)
                        print(f"  Identifié : {dev.get('name','?')} → {ip}", flush=True)
                        break
                except Exception:
                    pass
        print(f"TCP : {merged}/{len(devices)} identifiée(s)", flush=True)

    with open(DEVICES_FILE, 'w', encoding='utf-8') as f:
        json.dump(devices, f, ensure_ascii=False, indent=4)

    print(f"{len(devices)} device(s) sauvegardé(s) dans {DEVICES_FILE}:", flush=True)
    for d in devices:
        print(f"  {d.get('name', '?'):30s}  {d['id']}  ip={d.get('ip', '?')}", flush=True)


_pub_ip = {'t': 0, 'ip': ''}

def public_ip():
    """IP publique du Pi (cache 1 h) : le serveur n'accepte une prise nouvelle d'un projet Tuya partagé
    que si elle est dans la même maison (même IP publique)."""
    if time.time() - _pub_ip['t'] < 3600 and _pub_ip['ip']:
        return _pub_ip['ip']
    for url in ('https://api.ipify.org', 'https://ifconfig.me/ip', 'https://icanhazip.com'):
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                ip = resp.read().decode().strip()
            if ip and len(ip) < 46:
                _pub_ip.update(t=time.time(), ip=ip)
                return ip
        except Exception:
            pass
    return _pub_ip['ip']


def get(params):
    url = API_URL + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        print(f"Erreur HTTP : {e}", flush=True)
        return None


def debug(msg, flush=True):
    print(msg, flush=flush)
    if SEND_DEBUG != 1 or not _has_internet:
        return
    params = {
        'sdebug':   msg,
        'id':       FORWARDER_ID,
        'action':   'sdebug',
    }
    auth_params(params)
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    get(params)


def forwarder_setup(device_count):
    global SEND_INTERVAL, SEND_DEBUG, _has_internet
    ssid, ip = get_network_info()
    params = {
        'action':      'setup',
        'type':        'central_tuya',
        'infoType':    'central tuya',
        'id':          FORWARDER_ID,
        'deviceCount': device_count,
        'ssid':        ssid,
        'ip':          ip,
    }
    auth_params(params)
    u = load_pi_user()
    if u:
        params['_user'] = u
    r = get(params)
    if not r:
        _has_internet = False
        debug(f"Setup : erreur HTTP")
        return None
    if r.get('result') is False or r.get('action') == 'error':
        _has_internet = False
        debug(f"Setup : ERREUR cloud → {r.get('error', r)}")
        return None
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
    if save_tuya_creds(r.get('tuya')):
        debug("Setup : compte Tuya Cloud reçu de FWS")
    cmd = r.get('command', '')
    debug(f"Setup : OK  _user={u}  command={cmd or 'none'}  interval={SEND_INTERVAL}s  debug={SEND_DEBUG} ")
    return cmd


def poll_device_local(dev):
    ip  = dev.get('ip', '')
    key = dev.get('local_key', dev.get('key', ''))
    if not ip or not key:
        return None
    try:
        d = tinytuya.Device(
            dev_id=dev['id'],
            address=ip,
            local_key=key,
            version=float(dev.get('version', 3.3))
        )
        d.set_socketTimeout(1)
        status = d.status()
        if not status or 'Error' in status or 'dps' not in status:
            debug(f"  -> local status: {status}")
            return None
        dps = status['dps']
        return {
            'online':  1,
            'switch':  1 if dps.get('1', False) else 0,
            'current': int(dps.get('18', 0)),
            'power':   round(dps.get('19', 0) / 10.0, 1),
            'voltage': round(dps.get('20', 0) / 10.0, 1),
            'energy':  round(dps.get('17', 0) / 1000.0, 3),
        }
    except Exception as e:
        debug(f"  -> local error: {e}")
        return None


# État local par prise : {id: {'fails': n, 'since': ts}} — persisté pour survivre aux redémarrages
def _load_local_state():
    try:
        with open(LOCAL_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

_local_state = _load_local_state()

def _save_local_state():
    try:
        with open(LOCAL_FILE, 'w') as f:
            json.dump(_local_state, f)
    except Exception:
        pass

def use_local(dev):
    if LOCAL_POLL == '0':
        return False
    if LOCAL_POLL == '1':
        return True
    st = _local_state.get(dev['id'], {})
    if st.get('fails', 0) < LOCAL_FAIL_MAX:
        return True
    return time.time() - st.get('since', 0) > LOCAL_RETRY_H * 3600   # retest périodique

def local_result(dev, ok):
    st = _local_state.get(dev['id'], {})
    if ok:
        if st:
            _local_state.pop(dev['id'], None)
            _save_local_state()
        return
    st['fails'] = st.get('fails', 0) + 1
    st['since'] = time.time()
    _local_state[dev['id']] = st
    if st['fails'] == LOCAL_FAIL_MAX:
        debug(f"  -> local abandonné pour {dev.get('name', dev['id'])} (retest dans {LOCAL_RETRY_H:g}h)")
    _save_local_state()

def poll_device(cloud, dev):
    if use_local(dev):
        result = poll_device_local(dev)
        local_result(dev, result is not None)
        if result is not None:
            debug(f"  -> local ok (switch={result['switch']})")
            return result
        debug(f"  -> local failed, fallback cloud...")
    else:
        debug(f"  -> cloud")
    data = cloud.getstatus(dev['id'])
    if not data or not data.get('success') or 'result' not in data:
        debug(f"  -> cloud error: {data}")
        return None

    dps = {item['code']: item['value'] for item in data['result']}
    return {
        'online':  1,
        'switch':  1 if dps.get('switch_1', False) else 0,
        'current': dps.get('cur_current', 0),
        'power':   round(dps.get('cur_power', 0) / 10.0, 1),
        'voltage': round(dps.get('cur_voltage', 0) / 10.0, 1),
        'energy':  round(dps.get('add_ele', 0) / 1000.0, 3),
    }


# tinytuya.Cloud n'a pas de timeout réseau : un appel cloud peut bloquer indéfiniment
POLL_TIMEOUT = int(os.environ.get('POLL_TIMEOUT', '45'))
_last_progress = time.time()

def poll_device_timeout(cloud, dev):
    """poll_device dans un thread : retourne (terminé, valeurs)."""
    box = {}
    def run():
        try:
            box['v'] = poll_device(cloud, dev)
        except Exception as e:
            debug(f"  -> erreur poll: {e}")
            box['v'] = None
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(POLL_TIMEOUT)
    return (not t.is_alive()), box.get('v')

def stall_watchdog():
    """Quitte le process si la boucle principale n'avance plus : docker le relance (restart: unless-stopped)."""
    limit = max(600, SEND_INTERVAL * 5)
    while True:
        time.sleep(30)
        if time.time() - _last_progress > limit:
            print(f"[watchdog] boucle bloquée depuis plus de {limit}s — redémarrage", flush=True)
            os._exit(1)

def send_device(dev, values):
    params = {
        'action':   'datasend',
        'type':     'tuya',
        'infoType': 'relay tuya',
        'id':       dev['id'],
        'name':     dev.get('name', dev['id']),
        'ip':       dev.get('ip', ''),
        'wanIp':    dev.get('wan_ip', ''),
        'piIp':     public_ip(),
    }
    auth_params(params)
    # compte du Pi : une prise nouvelle rejoint directement le foyer du Pi (sinon « sans propriétaire »)
    u = load_pi_user()
    if u:
        params['_user'] = str(u)
    params.update(values)
    r = get(params)
    debug(f"  -> datasend réponse={r}")
    return r


def main():
    debug(f"tuya-forwarder démarré — id={FORWARDER_ID}  interval={SEND_INTERVAL}s  debug={SEND_DEBUG}")

    while not load_pi_user():
        debug("En attente du pi-manager (_user)...")
        time.sleep(5)

    devices = load_devices()
    debug(f"{len(devices)} device(s) chargé(s)")

    cloud = init_cloud(devices[0]['id'] if devices else '')
    if cloud.error:
        debug(f"Erreur init cloud: {cloud.error}")

    global _last_progress
    ignored = set()
    threading.Thread(target=stall_watchdog, daemon=True).start()
    while True:
        _last_progress = time.time()
        cmd = forwarder_setup(len(devices))
        global _cloud_changed
        if _cloud_changed:
            _cloud_changed = False
            cloud = init_cloud(devices[0]['id'] if devices else '')
            debug("Connexion Tuya Cloud refaite (nouveau compte)" + (f" — erreur : {cloud.error}" if cloud.error else ""))
        if cmd == 'refresh':
            debug("Commande refresh reçue — rechargement des devices Tuya...")
            refresh_devices()
            devices = load_devices()
            ignored.clear()
            cloud = init_cloud(devices[0]['id'] if devices else '')
            debug(f"{len(devices)} device(s) rechargé(s)")

        for dev in devices:
            if dev['id'] in ignored:
                continue
            name = dev.get('name', dev['id'])
            debug(f"Poll {name}...")
            _last_progress = time.time()
            done, values = poll_device_timeout(cloud, dev)
            if not done:
                # état inconnu : on n'envoie rien plutôt que de déclarer la prise hors ligne
                debug(f"  -> timeout {POLL_TIMEOUT}s, prise ignorée ce cycle")
                continue

            if values is None:
                values = {'online': 0}

            r = send_device(dev, values)
            if isinstance(r, dict) and r.get('action') == 'ignore':
                # prise d'un autre foyer (projet Tuya partagé) : plus interrogée jusqu'au prochain rechargement
                ignored.add(dev['id'])
                debug(f"  -> {name} : prise d'un autre foyer, écartée")

        debug(f"Cycle terminé, attente {SEND_INTERVAL}s")
        time.sleep(SEND_INTERVAL)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--refresh':
        refresh_devices()
    else:
        main()
