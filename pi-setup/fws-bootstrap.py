#!/usr/bin/env python3
"""
FWS Bootstrap — phase 1 du premier démarrage d'un Pi sans Ethernet.
1. Crée un AP sur wlan0 (nmcli, sans internet)
2. Sert un formulaire avec la liste des réseaux WiFi disponibles
3. Une fois soumis : configure NetworkManager, se connecte, lance setup.sh
"""
import subprocess, os, time, threading, socket, uuid
from html import escape as _esc
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs
from datetime import datetime

SETUP_URL      = "https://fws.tomboul.com/pi-setup/setup.sh"
SETUP_LOG      = "/boot/firmware/fws-setup.log"
DONE_FILE      = "/home/tomboul/.fws-setup-done"
DEVICE_ID_FILE = "/boot/firmware/fws-device-id.txt"


def get_device_id():
    try:
        with open('/proc/cpuinfo') as f:
            for line in f:
                if line.startswith('Serial'):
                    serial = line.split(':')[1].strip().lstrip('0') or '0'
                    did = 'pi-' + serial[-8:]
                    with open(DEVICE_ID_FILE, 'w') as fid:
                        fid.write(did)
                    return did
    except Exception:
        pass
    if os.path.exists(DEVICE_ID_FILE):
        return open(DEVICE_ID_FILE).read().strip()
    did = 'pi-' + uuid.uuid4().hex[:8]
    with open(DEVICE_ID_FILE, 'w') as f:
        f.write(did)
    return did


DEVICE_ID = get_device_id()
AP_SSID   = f"tomboul pi-manager {DEVICE_ID}"

available_nets = []   # [(ssid, signal_pct_str), ...] rempli avant AP
setup_running  = False

HTML_WAIT = """\
<!DOCTYPE html><html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="8;url=/">
<style>
body{font-family:sans-serif;margin:20px;background:#f5f5f5;text-align:center}
.card{background:#fff;border-radius:8px;padding:24px;max-width:360px;
      margin:40px auto;box-shadow:0 1px 3px rgba(0,0,0,.2)}
.spin{font-size:32px;animation:spin 1.2s linear infinite;display:inline-block}
@keyframes spin{to{transform:rotate(360deg)}}
p{color:#555;margin-top:12px}
</style>
</head>
<body>
<div class="card">
  <div class="spin">&#9696;</div>
  <p>Connexion au WiFi en cours…<br>
  L'installation démarrera automatiquement.<br>
  Cette page se rafraîchit dans 8 s.</p>
</div>
</body></html>
"""

HTML_DONE = """\
<!DOCTYPE html><html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:sans-serif;margin:20px;background:#f5f5f5;text-align:center}
.card{background:#fff;border-radius:8px;padding:24px;max-width:360px;
      margin:40px auto;box-shadow:0 1px 3px rgba(0,0,0,.2)}
.ok{color:#4caf50;font-size:48px}
p{color:#555}
</style>
</head>
<body>
<div class="card">
  <div class="ok">&#10003;</div>
  <p>Connecté au WiFi !<br>
  L'installation s'effectue en arrière-plan.<br>
  Ce Pi sera disponible sur le réseau local.</p>
</div>
</body></html>
"""


def log(msg):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        with open(SETUP_LOG, 'a') as f:
            f.write(line + '\n')
            f.flush()
            os.fsync(f.fileno())
    except Exception as e:
        print(f"[log-error] {e}", flush=True)


def signal_bar(pct):
    p = int(pct) if str(pct).isdigit() else 0
    if p >= 75: return '&#9608;&#9608;&#9608;&#9608;'
    if p >= 50: return '&#9608;&#9608;&#9608;&#9617;'
    if p >= 25: return '&#9608;&#9608;&#9617;&#9617;'
    return '&#9608;&#9617;&#9617;&#9617;'


def make_html_form(error=''):
    items = ''
    for ssid, sig in available_nets:
        s = _esc(ssid)
        items += (
            f'<button type="button" class="net" onclick="pick(this)" data-ssid="{s}">'
            f'<span class="bar">{signal_bar(sig)}</span>{s}</button>\n'
        )
    if not items:
        items = '<p class="empty">Aucun réseau détecté</p>'
    err_html = f'<p class="err">{_esc(error)}</p>' if error else ''
    return f"""<!DOCTYPE html><html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{{font-family:sans-serif;margin:20px;background:#f5f5f5}}
.card{{background:#fff;border-radius:8px;padding:16px;max-width:360px;margin:0 auto;box-shadow:0 1px 3px rgba(0,0,0,.2)}}
h2{{margin:0 0 10px;font-size:18px;color:#1976d2}}
.nets{{max-height:190px;overflow-y:auto;border:1px solid #ddd;border-radius:4px;margin-bottom:12px}}
.net{{display:block;width:100%;text-align:left;padding:9px 10px;border:none;
      border-bottom:1px solid #f0f0f0;background:none;cursor:pointer;font-size:14px}}
.net:last-child{{border-bottom:none}}
.net:hover{{background:#e3f2fd}}
.net.sel{{background:#bbdefb;font-weight:bold}}
.bar{{font-size:10px;color:#1976d2;margin-right:6px;vertical-align:middle}}
.empty{{padding:8px;color:#999;font-size:13px;margin:0}}
label{{display:block;font-size:13px;color:#555;margin-bottom:4px}}
input{{width:100%;box-sizing:border-box;padding:8px;border:1px solid #ddd;
      border-radius:4px;font-size:15px;margin-bottom:12px}}
.err{{color:#f44336;font-size:13px;margin:0 0 8px}}
button[type=submit]{{width:100%;padding:10px;background:#1976d2;color:#fff;
       border:none;border-radius:6px;font-size:16px;cursor:pointer}}
button[type=submit]:active{{background:#1565c0}}
.info{{font-size:12px;color:#999;margin-top:12px;text-align:center}}
</style>
</head>
<body>
<div class="card">
  <h2>Configuration WiFi</h2>
  <div class="nets">{items}</div>
  <form method="POST" action="/wifi">
    <label>Réseau (SSID)</label>
    <input id="ssid" name="ssid" type="text" autocomplete="off" spellcheck="false" required>
    {err_html}
    <label>Mot de passe</label>
    <input name="password" type="password" autocomplete="off">
    <button type="submit">Connecter</button>
  </form>
  <div class="info">Pi Gateway FWS — premier démarrage</div>
</div>
<script>
function pick(b){{
  document.querySelectorAll('.net').forEach(n=>n.classList.remove('sel'));
  b.classList.add('sel');
  document.getElementById('ssid').value=b.dataset.ssid;
  document.querySelector('input[name=password]').focus();
}}
</script>
</body></html>
"""


def has_internet(host="8.8.8.8", timeout=3):
    try:
        r = subprocess.run(
            ['ping', '-c', '1', '-W', str(timeout), host],
            capture_output=True, timeout=timeout + 1
        )
        return r.returncode == 0
    except Exception:
        return False


def wait_for_dns(hostname="fws.tomboul.com", retries=12, delay=5):
    for i in range(retries):
        try:
            socket.getaddrinfo(hostname, None)
            return True
        except socket.gaierror:
            log(f'[bootstrap] DNS pas encore prêt ({i+1}/{retries})…')
            time.sleep(delay)
    return False


def wait_for_interface(iface='wlan0', retries=24, delay=5):
    """Attend que l'interface WiFi soit listée par le noyau (max ~2 min)."""
    for i in range(retries):
        try:
            r = subprocess.run(['ip', 'link', 'show', iface], capture_output=True)
            if r.returncode == 0:
                log(f'[bootstrap] Interface {iface} disponible.')
                return True
        except Exception as e:
            log(f'[bootstrap] ip link exception: {e}')
        log(f'[bootstrap] En attente de {iface} ({i+1}/{retries})…')
        time.sleep(delay)
    return False


def wait_for_nm(retries=12, delay=5):
    """Attend que NetworkManager réponde à nmcli (max ~60 s)."""
    for i in range(retries):
        try:
            r = subprocess.run(
                ['nmcli', 'general', 'status'],
                capture_output=True, text=True, timeout=10
            )
            if r.returncode == 0:
                log('[bootstrap] NetworkManager prêt.')
                return True
            log(f'[bootstrap] nmcli status: {r.stdout.strip()} {r.stderr.strip()}')
        except Exception as e:
            log(f'[bootstrap] nmcli exception ({i+1}/{retries}): {e}')
        time.sleep(delay)
    return False


def scan_wifi(ifname='wlan0'):
    """Scanne les réseaux WiFi disponibles (wlan0 doit être en mode station)."""
    global available_nets
    try:
        subprocess.run(['nmcli', 'dev', 'wifi', 'rescan', 'ifname', ifname],
                       capture_output=True, timeout=10)
        time.sleep(3)
        r = subprocess.run(
            ['nmcli', '--escape', 'no', '-t', '-f', 'SSID,SIGNAL',
             'dev', 'wifi', 'list', 'ifname', ifname],
            capture_output=True, text=True, timeout=15
        )
        seen = set()
        nets = []
        for line in r.stdout.strip().split('\n'):
            if not line:
                continue
            # rsplit(':',1) : SIGNAL est toujours un entier en dernier champ
            parts = line.rsplit(':', 1)
            ssid = parts[0].strip()
            signal = parts[1].strip() if len(parts) > 1 else '0'
            if ssid and ssid not in seen:
                seen.add(ssid)
                nets.append((ssid, signal))
        nets.sort(key=lambda x: int(x[1]) if x[1].isdigit() else 0, reverse=True)
        available_nets = nets
        log(f'[bootstrap] {len(nets)} réseaux WiFi détectés.')
    except Exception as e:
        log(f'[bootstrap] scan_wifi exception: {e}')


def create_ap():
    try:
        subprocess.run(['nmcli', 'con', 'delete', 'fws-bootstrap'], capture_output=True)
        # Write keyfile directly — nmcli con add adds WEP by default even without wifi-sec params
        conf_path = '/etc/NetworkManager/system-connections/fws-bootstrap.nmconnection'
        conf = (
            '[connection]\nid=fws-bootstrap\ntype=wifi\n'
            'interface-name=wlan0\nautoconnect=false\n\n'
            f'[wifi]\nmode=ap\nssid={AP_SSID}\n\n'
            '[ipv4]\nmethod=shared\naddress1=192.168.1.1/24\n\n'
            '[ipv6]\nmethod=disabled\n'
        )
        with open(conf_path, 'w') as f:
            f.write(conf)
        os.chmod(conf_path, 0o600)
        r0 = subprocess.run(['nmcli', 'con', 'reload'], capture_output=True, text=True, timeout=10)
        if r0.returncode != 0:
            log(f'[bootstrap] nmcli reload error: {r0.stderr.strip()}')
        time.sleep(1)
        r = subprocess.run(
            ['nmcli', 'con', 'up', 'fws-bootstrap', 'ifname', 'wlan0'],
            capture_output=True, text=True, timeout=30
        )
        if r.returncode != 0:
            log(f'[bootstrap] nmcli up error (code {r.returncode}): {r.stdout.strip()} {r.stderr.strip()}')
            return False
        log(f'[bootstrap] AP démarré : {AP_SSID}')
        return True
    except Exception as e:
        log(f'[bootstrap] create_ap exception: {e}')
        return False


def connect_wifi(ssid, password):
    try:
        subprocess.run(['nmcli', 'con', 'delete', 'fws-home-wifi'], capture_output=True)
        cmd = [
            'nmcli', 'con', 'add', 'type', 'wifi', 'ifname', 'wlan0',
            'con-name', 'fws-home-wifi', 'autoconnect', 'yes',
            'ssid', ssid,
            'ipv4.method', 'auto',
            'ipv6.method', 'disabled',
        ]
        if password:
            cmd += ['wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', password]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, r.stderr
        subprocess.run(['nmcli', 'con', 'down', 'fws-bootstrap'], capture_output=True)
        r2 = subprocess.run(['nmcli', 'con', 'up', 'fws-home-wifi'],
                            capture_output=True, text=True, timeout=30)
        return r2.returncode == 0, r2.stderr
    except Exception as e:
        return False, str(e)


def run_setup():
    global setup_running
    for attempt in range(1, 4):
        log(f'[bootstrap] Téléchargement setup.sh (tentative {attempt}/3)…')
        with open(SETUP_LOG, 'a') as fh:
            r = subprocess.run(
                f'curl -fsSL -o /tmp/fws-setup.sh {SETUP_URL} && bash /tmp/fws-setup.sh',
                shell=True, stdout=fh, stderr=fh
            )
        if r.returncode == 0:
            open(DONE_FILE, 'w').write('done')
            setup_running = False
            log('[bootstrap] setup.sh terminé.')
            return
        log(f'[bootstrap] Échec tentative {attempt} (code {r.returncode}).')
        if attempt < 3:
            time.sleep(30)
    log('[bootstrap] setup.sh échoué 3 fois — nouvelle tentative au prochain démarrage.')
    setup_running = False


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if os.path.exists(DONE_FILE):
            body = HTML_DONE.encode()
        elif setup_running:
            body = HTML_WAIT.encode()
        else:
            body = make_html_form().encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        global setup_running
        length = int(self.headers.get('Content-Length', 0))
        data = parse_qs(self.rfile.read(length).decode())
        ssid     = data.get('ssid', [''])[0].strip()
        password = data.get('password', [''])[0]

        if not ssid:
            self._redirect('/')
            return

        ok, err = connect_wifi(ssid, password)
        if ok:
            log(f'[bootstrap] Connecté à {ssid}')
            setup_running = True
            threading.Thread(target=run_setup, daemon=True).start()
            body = HTML_WAIT.encode()
        else:
            log(f'[bootstrap] Échec connexion {ssid}: {err}')
            body = make_html_form(error='Connexion échouée. Vérifiez le mot de passe.').encode()

        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, url):
        self.send_response(303)
        self.send_header('Location', url)
        self.end_headers()

    def log_message(self, fmt, *args):
        pass


if __name__ == '__main__':
    if os.path.exists(DONE_FILE):
        log('[bootstrap] Setup déjà effectué — arrêt.')
        raise SystemExit(0)

    log('[bootstrap] Vérification internet sur eth0…')
    time.sleep(5)
    if has_internet():
        log('[bootstrap] Internet OK → attente résolution DNS…')
        if not wait_for_dns():
            log('[bootstrap] DNS inaccessible après 60 s — nouvelle tentative au prochain démarrage.')
            raise SystemExit(1)
        log('[bootstrap] DNS OK → lancement setup.sh direct')
        setup_running = True
        run_setup()
        raise SystemExit(0)

    log('[bootstrap] Pas d\'internet — attente interface wlan0…')
    if not wait_for_interface('wlan0'):
        log('[bootstrap] wlan0 introuvable après 2 min — abandon.')
        raise SystemExit(1)

    log('[bootstrap] Attente NetworkManager…')
    if not wait_for_nm():
        log('[bootstrap] NetworkManager inaccessible après 60 s — abandon.')
        raise SystemExit(1)

    log('[bootstrap] Scan des réseaux WiFi disponibles…')
    scan_wifi('wlan0')

    if not create_ap():
        log("[bootstrap] Impossible de créer l'AP — abandon.")
        raise SystemExit(1)

    log('[bootstrap] Serveur HTTP démarré sur 0.0.0.0:80')
    HTTPServer(('0.0.0.0', 80), Handler).serve_forever()
