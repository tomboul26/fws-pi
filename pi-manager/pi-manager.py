#!/usr/bin/env python3

import http.client
import json
import os
import socket as _socket
import socketserver
import subprocess
import sys
import time
import threading
import uuid
import urllib.request
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

__version__ = '1.1'

# ─── Config ───────────────────────────────────────────────────────────────────

API_URL        = os.environ.get('API_URL', '')
API_TOKEN      = os.environ.get('API_TOKEN', '')
SEND_INTERVAL  = int(os.environ.get('SEND_INTERVAL', '300'))
CLAIM_PORT     = int(os.environ.get('CLAIM_PORT', '7788'))
NET_CHECK_INTERVAL = int(os.environ.get('NET_CHECK_INTERVAL', '60'))   # test accès FWS (s)
NET_FAIL_MAX       = int(os.environ.get('NET_FAIL_MAX', '3'))          # échecs avant réparation
FALLBACK_DNS       = os.environ.get('FALLBACK_DNS', '1.1.1.1 8.8.8.8').split()
CONFIG_FILE    = '/pi-data/config.json'
DOCKER_SOCK    = '/var/run/docker.sock'
FORWARDERS_DIR = os.environ.get('FORWARDERS_DIR', '/forwarders')

FORWARDER_DEFS = {
    'tuya':   {'script': 'tuya-forwarder/forwarder.py',   'container': os.environ.get('TUYA_CONTAINER',   'tuya-forwarder-1')},
    'rtl433': {'script': 'rtl433-forwarder/forwarder.py', 'container': os.environ.get('RTL433_CONTAINER', 'rtl433-forwarder-1')},
}


# ─── Config partagée ──────────────────────────────────────────────────────────

def load_config():
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE) as f:
                return json.load(f)
    except Exception:
        pass
    return {}

def save_config(cfg):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w') as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)

def resolve_id():
    cfg = load_config()
    if cfg.get('_id'):
        return cfg['_id']
    new_id = 'pi-' + uuid.uuid4().hex[:8]
    cfg['_id'] = new_id
    save_config(cfg)
    return new_id


# ─── Réseau ───────────────────────────────────────────────────────────────────

def get_network_info():
    """Retourne (connection_type, ssid, ip)."""
    try:
        with open('/proc/net/route') as f:
            for line in f.readlines()[1:]:
                parts = line.strip().split()
                if len(parts) > 1 and parts[1] == '00000000':
                    iface = parts[0]
                    break
            else:
                return 'ethernet', '', ''
        ip = ''
        try:
            r = subprocess.run(['ip', '-4', 'addr', 'show', iface],
                               capture_output=True, text=True, timeout=3)
            for line in r.stdout.splitlines():
                if line.strip().startswith('inet '):
                    ip = line.strip().split()[1].split('/')[0]
                    break
        except Exception:
            pass
        if os.path.exists(f'/sys/class/net/{iface}/wireless'):
            try:
                r = subprocess.run(['iwgetid', iface, '--raw'],
                                   capture_output=True, text=True, timeout=3)
                return 'wifi', r.stdout.strip(), ip
            except Exception:
                return 'wifi', '', ip
        return 'ethernet', '', ip
    except Exception:
        return 'ethernet', '', ''


# ─── WiFi ─────────────────────────────────────────────────────────────────────

_ap_cache = {'t': 0, 'ssid': ''}

def ap_ssid():
    """Nom du WiFi diffusé par le point d'accès du Pi (interface uap0), '' si aucun.
    Permet à l'app de reconnaître ce WiFi comme celui d'un Pi déjà associé. Mis en cache 5 min."""
    if time.time() - _ap_cache['t'] < 300:
        return _ap_cache['ssid']
    ssid = ''
    try:
        ssid = subprocess.run(['iwgetid', 'uap0', '--raw'], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        pass
    if not ssid:
        # iwgetid ne répond pas toujours en mode AP : connexion NetworkManager en mode « ap »
        try:
            r = subprocess.run(['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show'],
                               capture_output=True, text=True, timeout=10)
            for line in r.stdout.splitlines():
                name, _, ctype = line.replace('\\:', '\0').rpartition(':')
                if ctype != '802-11-wireless':
                    continue
                g = subprocess.run(['nmcli', '-g', '802-11-wireless.mode,802-11-wireless.ssid', 'connection', 'show',
                                    name.replace('\0', ':')], capture_output=True, text=True, timeout=10)
                mode, _, s = g.stdout.strip().partition('\n')
                if mode.strip() == 'ap' and s.strip():
                    ssid = s.strip()
                    break
        except Exception:
            pass
    _ap_cache.update(t=time.time(), ssid=ssid)
    return ssid

def connect_wifi(ssid, password):
    # Ne pas reconnecter si déjà sur ce réseau
    try:
        r = subprocess.run(['iwgetid', '--raw'], capture_output=True, text=True, timeout=3)
        if r.stdout.strip() == ssid:
            print(f"[wifi] déjà connecté à {ssid}", flush=True)
            return True
    except Exception:
        pass
    try:
        subprocess.run(['nmcli', 'connection', 'delete', ssid],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    try:
        r = subprocess.run(
            ['nmcli', 'connection', 'add', 'type', 'wifi', 'con-name', ssid,
             'ifname', '*', 'ssid', ssid,
             'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', password],
            capture_output=True, text=True, timeout=30
        )
        if r.returncode != 0:
            print(f"[wifi] add failed: {r.stderr.strip()}", flush=True)
            return False
        ensure_fallback_dns(ssid)
        r = subprocess.run(
            ['nmcli', 'connection', 'up', ssid],
            capture_output=True, text=True, timeout=30
        )
        ok = r.returncode == 0
        print(f"[wifi] connect {ssid}: {'ok' if ok else r.stderr.strip()}", flush=True)
        return ok
    except Exception as e:
        print(f"[wifi] erreur: {e}", flush=True)
        return False


# ─── Watchdog réseau ──────────────────────────────────────────────────────────
# Si FWS est injoignable : DNS de secours sur toutes les connexions WiFi connues,
# puis bascule vers un autre WiFi connu et visible qui a accès à internet.

def _nmcli(*args, timeout=30):
    return subprocess.run(['nmcli', *args], capture_output=True, text=True, timeout=timeout)

def _tcp_ok(host, port, timeout=5):
    try:
        with _socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False

def fws_reachable():
    host = urllib.parse.urlparse(API_URL).hostname or 'fws.tomboul.com'
    return _tcp_ok(host, 443)

def internet_reachable():
    # IP directe : ne dépend pas du DNS
    return any(_tcp_ok(ip, 53, 3) for ip in FALLBACK_DNS)

def wifi_connections():
    """Connexions WiFi client connues de NetworkManager : [(nom, ssid)] (hors point d'accès uap0)."""
    out = []
    try:
        r = _nmcli('-t', '-f', 'NAME,TYPE', 'connection', 'show')
        for line in r.stdout.splitlines():
            name, _, ctype = line.replace('\\:', '\0').rpartition(':')
            name = name.replace('\0', ':')
            if ctype != '802-11-wireless':
                continue
            g = _nmcli('-g', '802-11-wireless.mode,802-11-wireless.ssid', 'connection', 'show', name)
            mode, _, ssid = g.stdout.strip().partition('\n')
            if mode.strip() == 'ap':
                continue
            out.append((name, ssid.strip() or name))
    except Exception as e:
        print(f"[net] liste connexions: {e}", flush=True)
    return out

def ensure_fallback_dns(name):
    """Ajoute les DNS publics à la connexion (en plus de ceux du DHCP). Retourne True si modifiée."""
    try:
        cur = _nmcli('-g', 'ipv4.dns', 'connection', 'show', name).stdout.replace(',', ' ').split()
        missing = [d for d in FALLBACK_DNS if d not in cur]
        if not missing:
            return False
        for d in missing:
            _nmcli('connection', 'modify', name, '+ipv4.dns', d)
        print(f"[net] {name}: DNS secours ajoutés {missing}", flush=True)
        return True
    except Exception as e:
        print(f"[net] DNS {name}: {e}", flush=True)
        return False

def active_wifi_connection():
    try:
        r = _nmcli('-t', '-f', 'NAME,DEVICE', 'connection', 'show', '--active')
        for line in r.stdout.splitlines():
            name, _, dev = line.replace('\\:', '\0').rpartition(':')
            if dev == 'wlan0':
                return name.replace('\0', ':')
    except Exception:
        pass
    return None

def recover_network():
    active = active_wifi_connection()
    changed = [name for name, _ in wifi_connections() if ensure_fallback_dns(name)]
    if active and active in changed:
        _nmcli('device', 'reapply', 'wlan0')
        time.sleep(5)
    if fws_reachable():
        print(f"[net] rétabli (DNS) sur {active}", flush=True)
        return True
    if internet_reachable():
        # internet OK mais FWS non : DNS ou serveur FWS en cause, changer de WiFi n'aidera pas
        print(f"[net] internet OK mais FWS injoignable — pas de bascule WiFi", flush=True)
        return False

    # Pas d'internet sur ce WiFi : essayer les autres réseaux connus visibles, meilleur signal d'abord
    visible = {}
    try:
        r = _nmcli('-t', '-f', 'SSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'yes', timeout=45)
        for line in r.stdout.splitlines():
            ssid, _, sig = line.replace('\\:', '\0').rpartition(':')
            ssid = ssid.replace('\0', ':')
            if ssid:
                visible[ssid] = max(visible.get(ssid, 0), int(sig or 0))
    except Exception as e:
        print(f"[net] scan: {e}", flush=True)
    candidates = sorted(
        [(name, ssid) for name, ssid in wifi_connections() if ssid in visible],
        key=lambda c: (c[0] == active, -visible[c[1]])   # connexion actuelle en dernier
    )
    for name, ssid in candidates:
        print(f"[net] essai {name} ({ssid}, signal {visible[ssid]}%)", flush=True)
        r = _nmcli('connection', 'up', name, timeout=60)
        if r.returncode != 0:
            print(f"[net] {name}: {r.stderr.strip()}", flush=True)
            continue
        time.sleep(5)
        if fws_reachable():
            print(f"[net] rétabli via {name}", flush=True)
            return True
    print(f"[net] aucun WiFi connu avec accès internet", flush=True)
    return False

def network_watchdog():
    fails, backoff = 0, 1
    while True:
        time.sleep(NET_CHECK_INTERVAL)
        if fws_reachable():
            if fails:
                print(f"[net] FWS joignable", flush=True)
            fails, backoff = 0, 1
            continue
        fails += 1
        print(f"[net] FWS injoignable ({fails}/{NET_FAIL_MAX * backoff})", flush=True)
        if fails < NET_FAIL_MAX * backoff:
            continue
        fails = 0
        backoff = 1 if recover_network() else min(backoff * 2, 10)


# ─── Docker API (via Unix socket, sans dépendance externe) ────────────────────

def _docker(method, path, body=None):
    try:
        sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        sock.connect(DOCKER_SOCK)
        conn = http.client.HTTPConnection('localhost')
        conn.sock = sock
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    except Exception as e:
        print(f"[docker] API error {path}: {e}", flush=True)
        return None, None

def docker_restart(container):
    status, _ = _docker('POST', f'/containers/{container}/restart')
    ok = status in (204, 200)
    print(f"[docker] restart {container}: {'ok' if ok else f'status={status}'}", flush=True)
    return ok

def container_status(container):
    status, body = _docker('GET', f'/containers/{container}/json')
    if status == 200:
        try:
            return json.loads(body)['State']['Status']
        except Exception:
            pass
    return 'absent'

def compose_up(key):
    fwd = FORWARDER_DEFS[key]
    d = os.path.join(FORWARDERS_DIR, os.path.dirname(fwd['script']))
    r = subprocess.run(['docker', 'compose', 'up', '-d', '--build'],
                       cwd=d, capture_output=True, text=True, timeout=180)
    ok = r.returncode == 0
    print(f"[docker] compose up {key}: {'ok' if ok else r.stderr.strip()}", flush=True)
    return ok

def compose_down(key):
    fwd = FORWARDER_DEFS[key]
    d = os.path.join(FORWARDERS_DIR, os.path.dirname(fwd['script']))
    r = subprocess.run(['docker', 'compose', 'down'],
                       cwd=d, capture_output=True, text=True, timeout=60)
    ok = r.returncode == 0
    print(f"[docker] compose down {key}: {'ok' if ok else r.stderr.strip()}", flush=True)
    return ok


# ─── OTA ──────────────────────────────────────────────────────────────────────

def check_ota(r):
    cfg = load_config()
    versions = cfg.get('versions', {})

    for key, fwd in FORWARDER_DEFS.items():
        cloud_ver = r.get(f'{key}_version', '')
        bin_url   = r.get(f'{key}_bin', '')
        if not cloud_ver or not bin_url or cloud_ver == versions.get(key, ''):
            continue
        print(f"[ota] {key}: {versions.get(key,'?')} → {cloud_ver}", flush=True)
        script = os.path.join(FORWARDERS_DIR, fwd['script'])
        try:
            with urllib.request.urlopen(bin_url, timeout=30) as resp:
                content = resp.read()
            with open(script, 'wb') as f:
                f.write(content)
            docker_restart(fwd['container'])
            versions[key] = cloud_ver
            cfg['versions'] = versions
            save_config(cfg)
            print(f"[ota] {key}: mis à jour → {script}", flush=True)
        except Exception as e:
            print(f"[ota] {key} erreur: {e}", flush=True)

    # Self OTA
    cloud_ver = r.get('pi_version', '')
    bin_url   = r.get('pi_bin', '')
    if cloud_ver and bin_url and cloud_ver != versions.get('pi', __version__):
        print(f"[ota] pi-manager: {versions.get('pi', __version__)} → {cloud_ver}", flush=True)
        script = os.path.join(FORWARDERS_DIR, 'pi-manager/pi-manager.py')
        try:
            with urllib.request.urlopen(bin_url, timeout=30) as resp:
                content = resp.read()
            with open(script, 'wb') as f:
                f.write(content)
            versions['pi'] = cloud_ver
            cfg['versions'] = versions
            save_config(cfg)
            print(f"[ota] pi-manager: redémarrage...", flush=True)
            os.execv(sys.executable, [sys.executable] + sys.argv)
        except Exception as e:
            print(f"[ota] pi-manager erreur: {e}", flush=True)


# ─── Cloud heartbeat ──────────────────────────────────────────────────────────

def check_command(cmd):
    if   cmd == 'restart_rtl433': docker_restart(FORWARDER_DEFS['rtl433']['container'])
    elif cmd == 'restart_tuya':   docker_restart(FORWARDER_DEFS['tuya']['container'])
    elif cmd == 'start_rtl433':   compose_up('rtl433')
    elif cmd == 'start_tuya':     compose_up('tuya')
    elif cmd == 'stop_rtl433':    compose_down('rtl433')
    elif cmd == 'stop_tuya':      compose_down('tuya')
    else: print(f"[command] inconnu: {cmd}", flush=True)


def cloud_setup(pi_id):
    cfg = load_config()
    if not cfg.get('_user'):
        return None
    connection, ssid, ip = get_network_info()
    params = {
        'action':   'setup',
        'type':     'pi',
        'infoType': 'pi manager',
        'id':       pi_id,
        '_user':    cfg['_user'],
        'ssid':     ssid or connection,
        'ip':       ip,
        'version':  __version__,
        'versions':         json.dumps(cfg.get('versions', {})),
        'forwarder_status': json.dumps({
            key: container_status(fwd['container'])
            for key, fwd in FORWARDER_DEFS.items()
        }),
    }
    # identification : clé API du compte reçue à l'association ; sinon ancien jeton global (transition)
    if cfg.get('apiKey'):
        params['apiKey'] = cfg['apiKey']
    else:
        params['token'] = API_TOKEN
    url = API_URL + '?' + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        print(f"[setup] erreur: {e}", flush=True)
        return None


# ─── Claim HTTP server ────────────────────────────────────────────────────────

class _ThreadedHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True

class _ClaimHandler(BaseHTTPRequestHandler):
    pi_id = ''

    def log_message(self, fmt, *args): pass

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        cfg = load_config()
        connection, ssid, ip = get_network_info()
        if self.path == '/info':
            self._json(200, {
                'id':         _ClaimHandler.pi_id,
                'type':       'pi',
                'claimed':    bool(cfg.get('_user')),
                'connection': connection,
                'ssid':       ssid,
                'ip':         ip,
                'apSsid':     ap_ssid(),    # WiFi diffusé par le point d'accès du Pi (uap0)
            })
        elif self.path == '/status':
            self._json(200, {
                'id':         _ClaimHandler.pi_id,
                '_user':      cfg.get('_user', 0),
                '_userNom':   cfg.get('_userNom', ''),
                'connection': connection,
                'ssid':       ssid,
                'ip':         ip,
                'versions':   cfg.get('versions', {}),
            })
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        if self.path == '/claim':
            try:
                length = int(self.headers.get('Content-Length', 0))
                data   = json.loads(self.rfile.read(length))
                user   = int(data.get('_user', 0))
                if user > 0:
                    cfg = load_config()
                    cfg['_user']    = user
                    cfg['_userNom'] = data.get('_userNom', '')
                    # clé API du compte : sert ensuite à s'identifier auprès de FWS (plus de secret dans setup.sh)
                    key = ''.join(c for c in str(data.get('apiKey', '')) if c in '0123456789abcdefABCDEF')
                    if key:
                        cfg['apiKey'] = key
                    if data.get('ssid'):
                        cfg['ssid']       = data['ssid']
                        cfg['password']   = data.get('password', '')
                        cfg['connection'] = 'wifi'
                    save_config(cfg)
                    print(f"[claim] _user={user}  ssid={data.get('ssid','')}", flush=True)
                    if data.get('ssid') and data.get('password'):
                        threading.Thread(
                            target=connect_wifi,
                            args=(data['ssid'], data['password']),
                            daemon=True
                        ).start()
                    self._json(200, {'ok': True, 'id': _ClaimHandler.pi_id})
                    return
            except Exception as e:
                print(f"[claim] erreur: {e}", flush=True)
            self._json(400, {'ok': False})
        else:
            self.send_response(404); self.end_headers()


def start_claim_server(pi_id):
    _ClaimHandler.pi_id = pi_id
    server = _ThreadedHTTPServer(('', CLAIM_PORT), _ClaimHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[claim] port {CLAIM_PORT}  GET /info  POST /claim  GET /status", flush=True)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    pi_id = resolve_id()
    start_claim_server(pi_id)
    threading.Thread(target=network_watchdog, daemon=True).start()

    print(f"[pi-manager] v{__version__}  id={pi_id}  interval={SEND_INTERVAL}s", flush=True)
    cfg = load_config()
    if cfg.get('_user'):
        print(f"[pi-manager] _user={cfg['_user']} ({cfg.get('_userNom','')}) — actif", flush=True)
    else:
        print(f"[pi-manager] Sans utilisateur — en attente de claim sur port {CLAIM_PORT}", flush=True)

    while True:
        time.sleep(SEND_INTERVAL)
        cfg = load_config()
        if not cfg.get('_user'):
            print(f"[pi-manager] En attente de claim...", flush=True)
            continue
        r = cloud_setup(pi_id)
        if r:
            cmd = r.get('command', '')
            print(f"[pi-manager] Setup OK  command={cmd or 'none'}", flush=True)
            check_ota(r)
            if cmd:
                check_command(cmd)
        else:
            print(f"[pi-manager] Setup échec", flush=True)


if __name__ == '__main__':
    main()
