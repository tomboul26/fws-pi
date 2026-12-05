#!/usr/bin/env python3
"""
FWS Pi Gateway — serveur HTTP en mode AP (192.168.1.1:80)
Sert la page de statut + association dans l'iframe de l'app fws-app.
Aucune dépendance externe — http.server standard Python 3.

L'app ouvre http://192.168.1.1/?_user=<index>&_userNom=<nom>
  - Pi non associé        → formulaire « Associer à mon compte » (+ WiFi optionnel)
  - associé à ce compte   → « Associé à votre compte »
  - associé à un autre    → nom du propriétaire, invitation à demander un partage
L'association passe par le pi-manager local (http://127.0.0.1:7788/claim).
Pas de ré-association depuis cette page : un Pi déjà associé ne change pas de propriétaire ici.
"""
import html
import json
import os
import subprocess
import urllib.parse
import urllib.request
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler

BASE_DIR       = '/home/tomboul/forwarders'
DEVICES_FILE   = f'{BASE_DIR}/smartPlug/devices.json'
SENSORS_FILE   = f'{BASE_DIR}/rtl433-forwarder/data/sensors.json'
DEVICE_ID_FILE = f'{BASE_DIR}/device_id.txt'
PI_MANAGER     = 'http://127.0.0.1:7788'

# USB vendor:product IDs des dongles RTL-SDR courants (puce Realtek RTL283x)
RTLSDR_IDS = {'0bda:2832', '0bda:2838', '0bda:2836', '0bda:2837', '0bda:2840'}


def get_device_id():
    if os.path.exists(DEVICE_ID_FILE):
        return open(DEVICE_ID_FILE).read().strip()
    did = 'pi-' + uuid.uuid4().hex[:8]
    open(DEVICE_ID_FILE, 'w').write(did)
    return did


def check_rtlsdr():
    try:
        out = subprocess.run(['lsusb'], capture_output=True, text=True, timeout=3).stdout
        return any(uid in out for uid in RTLSDR_IDS)
    except Exception:
        return False


def count_tuya():
    try:
        return len(json.load(open(DEVICES_FILE)))
    except Exception:
        return 0


def count_sensors():
    try:
        data = json.load(open(SENSORS_FILE))
        return len([s for s in data.get('sensors', []) if s.get('valid') == 'validé'])
    except Exception:
        return 0


def pi_manager(path, body=None):
    """Appel au pi-manager local. Retourne le JSON ou None si injoignable."""
    try:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(PI_MANAGER + path, data=data,
                                     headers={'Content-Type': 'application/json'} if data else {})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def wifi_list():
    """Réseaux WiFi visibles (hors point d'accès du Pi), meilleur signal d'abord."""
    try:
        out = subprocess.run(['nmcli', '-t', '-f', 'SSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'yes'],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return []
    best = {}
    for line in out.splitlines():
        ssid, _, sig = line.replace('\\:', '\0').rpartition(':')
        ssid = ssid.replace('\0', ':')
        if not ssid:
            continue
        try:
            sig = int(sig)
        except ValueError:
            sig = 0
        best[ssid] = max(best.get(ssid, 0), sig)
    return sorted(best.items(), key=lambda x: -x[1])


DEVICE_ID = get_device_id()

PAGE = """\
<!DOCTYPE html><html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{{font-family:sans-serif;margin:12px;background:#f5f5f5}}
.card{{background:#fff;border-radius:8px;padding:12px;margin-bottom:10px;
       box-shadow:0 1px 3px rgba(0,0,0,.15)}}
h3{{margin:0 0 6px;font-size:11px;color:#888;text-transform:uppercase;letter-spacing:.5px}}
.val{{font-size:20px;font-weight:bold;color:#212121}}
.ok{{color:#4caf50}}.err{{color:#f44336}}.warn{{color:#e65100}}
.sub{{font-size:11px;color:#999;margin-top:3px}}
.txt{{font-size:14px;color:#444;margin-top:6px}}
button{{margin-top:10px;padding:8px 16px;background:#1976d2;color:#fff;
        border:none;border-radius:6px;font-size:14px;cursor:pointer}}
button.main{{width:100%;padding:12px;font-size:15px;background:#2e7d32}}
button:disabled{{background:#9e9e9e}}
select,input{{width:100%;box-sizing:border-box;padding:8px;margin-top:6px;font-size:14px;
             border:1px solid #ccc;border-radius:6px}}
#msg,#cmsg{{margin-top:8px;font-size:13px;color:#666}}
</style>
</head>
<body>
<div class="card">
  <h3>Pi Gateway</h3>
  <div class="val">central radio</div>
  <div class="sub">id&nbsp;: {pi_id}</div>
</div>
<div class="card">
  <h3>Compte FWS</h3>
  {claim_html}
</div>
<div class="card">
  <h3>Dongle RTL-SDR</h3>
  <div class="val {rtlsdr_class}">{rtlsdr_label}</div>
</div>
<div class="card">
  <h3>Prises Tuya</h3>
  <div class="val">{tuya_count}</div>
  <button onclick="refresh()">Actualiser depuis cloud</button>
  <div id="msg"></div>
</div>
<div class="card">
  <h3>Capteurs 433 MHz valid&eacute;s</h3>
  <div class="val">{sensor_count}</div>
</div>
<script>
var USER = {user_json}, USER_NOM = {user_nom_json}, USER_KEY = {user_key_json};
function refresh(){{
  document.getElementById('msg').textContent='Actualisation...';
  fetch('/refresh').then(r=>r.json()).then(d=>{{
    document.getElementById('msg').textContent = d.ok
      ? d.count+' prise(s) mise(s) à jour'
      : 'Erreur : '+d.error;
    setTimeout(()=>location.reload(), 1500);
  }}).catch(()=>document.getElementById('msg').textContent='Erreur réseau');
}}
function esc(s){{ return String(s).replace(/[&<>"']/g, c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]); }}
function loadWifi(){{
  var sel = document.getElementById('ssid');
  if(!sel) return;
  fetch('/wifi').then(r=>r.json()).then(d=>{{
    sel.innerHTML = '<option value="">— garder la connexion actuelle —</option>' +
      d.map(w=>'<option value="'+esc(w.ssid)+'">'+esc(w.ssid)+' ('+w.signal+'%)</option>').join('');
  }}).catch(()=>{{ sel.innerHTML='<option value="">Scan WiFi indisponible</option>'; }});
}}
function claim(){{
  var b = document.getElementById('claimBtn'), m = document.getElementById('cmsg');
  var ssid = (document.getElementById('ssid')||{{}}).value || '';
  var pwd  = (document.getElementById('pwd')||{{}}).value || '';
  if(ssid && !pwd){{ m.textContent='Mot de passe WiFi requis pour '+ssid; return; }}
  b.disabled = true; b.textContent = 'Association...';
  fetch('/claim', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{_user: USER, _userNom: USER_NOM, apiKey: USER_KEY, ssid: ssid, password: pwd}})}})
  .then(r=>r.json()).then(d=>{{
    if(d.ok){{
      m.className='ok';
      m.innerHTML='&#10003; Pi associé à votre compte.' + (ssid ? '<br>Connexion au WiFi '+esc(ssid)+' en cours : ce point d\\'accès peut se couper.' : '');
      setTimeout(()=>location.reload(), 4000);
    }} else {{
      m.className='err'; m.textContent='Échec : '+(d.error||'erreur'); b.disabled=false; b.textContent='Associer à mon compte';
    }}
  }}).catch(()=>{{ m.className='err'; m.textContent='Erreur réseau'; b.disabled=false; b.textContent='Associer à mon compte'; }});
}}
loadWifi();
</script>
</body></html>
"""


def claim_section(user, user_nom, status):
    """Bloc « Compte FWS » selon l'état d'association du Pi."""
    if status is None:
        return '<div class="val err">Pi-manager injoignable</div>' \
               '<div class="txt">Le service d\'association ne répond pas. Réessayez dans une minute.</div>'
    owner = int(status.get('_user') or 0)
    owner_nom = html.escape(status.get('_userNom') or '')
    if owner and user and owner == user:
        return '<div class="val ok">&#10003; Associ&eacute; &agrave; votre compte</div>'
    if owner:
        return ('<div class="val warn">D&eacute;j&agrave; associ&eacute;</div>'
                '<div class="txt">Ce Pi appartient au compte <b>' + (owner_nom or 'd\'un autre utilisateur') + '</b>.'
                ' Pour voir ses appareils, demandez-lui de vous inviter dans son foyer'
                ' (FWS &rarr; Donn&eacute;es &rarr; Mon foyer).</div>')
    if not user:
        return ('<div class="val err">Non associ&eacute;</div>'
                '<div class="txt">Ouvrez cette page depuis l\'application FWS (Ajouter appareil),'
                ' connect&eacute; &agrave; votre compte, pour associer ce Pi.</div>')
    return ('<div class="val err">Non associ&eacute;</div>'
            '<div class="txt">WiFi de la maison (optionnel) :</div>'
            '<select id="ssid"><option value="">Recherche des r&eacute;seaux...</option></select>'
            '<input id="pwd" type="password" placeholder="Mot de passe WiFi">'
            '<button id="claimBtn" class="main" onclick="claim()">Associer &agrave; mon compte</button>'
            '<div id="cmsg"></div>')


def do_refresh():
    """Lance --refresh puis redémarre le container tuya-forwarder."""
    tuya_dir = f'{BASE_DIR}/tuya-forwarder'
    subprocess.run(
        ['docker', 'compose', 'run', '--rm', 'tuya-forwarder', '--refresh'],
        cwd=tuya_dir, capture_output=True, timeout=60
    )
    subprocess.run(
        ['docker', 'compose', 'restart'],
        cwd=tuya_dir, capture_output=True, timeout=30
    )
    return count_tuya()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        body = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text/') else ''))
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == '/refresh':
            try:
                self._send(200, {'ok': True, 'count': do_refresh()})
            except Exception as e:
                self._send(200, {'ok': False, 'error': str(e)})
            return
        if url.path == '/wifi':
            self._send(200, [{'ssid': s, 'signal': g} for s, g in wifi_list()])
            return

        q = urllib.parse.parse_qs(url.query)
        try:
            user = int((q.get('_user') or ['0'])[0] or 0)
        except ValueError:
            user = 0
        user_nom = (q.get('_userNom') or [''])[0]
        # clé API du compte (transmise par l'app) : remise au pi-manager à l'association
        user_key = ''.join(c for c in (q.get('_k') or [''])[0] if c in '0123456789abcdefABCDEF')
        status = pi_manager('/status')
        rtlsdr = check_rtlsdr()
        body = PAGE.format(
            pi_id         = html.escape((status or {}).get('id') or DEVICE_ID),
            claim_html    = claim_section(user, user_nom, status),
            rtlsdr_class  = 'ok'  if rtlsdr else 'err',
            rtlsdr_label  = '&#10003; Connect&eacute;' if rtlsdr else '&#10007; Non d&eacute;tect&eacute;',
            tuya_count    = count_tuya(),
            sensor_count  = count_sensors(),
            user_json     = json.dumps(user),
            user_nom_json = json.dumps(user_nom).replace('<', '\\u003c'),
            user_key_json = json.dumps(user_key),
        )
        self._send(200, body, 'text/html')

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != '/claim':
            self._send(404, {'ok': False, 'error': 'not found'})
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(length) or b'{}')
            user = int(data.get('_user') or 0)
        except Exception:
            self._send(400, {'ok': False, 'error': 'requête invalide'})
            return
        if user <= 0:
            self._send(200, {'ok': False, 'error': 'utilisateur inconnu (ouvrir depuis l\'app connectée)'})
            return
        status = pi_manager('/status')
        if status is None:
            self._send(200, {'ok': False, 'error': 'pi-manager injoignable'})
            return
        if int(status.get('_user') or 0):
            # pas de ré-association depuis le point d'accès : propriétaire unique, partage côté FWS
            self._send(200, {'ok': False, 'error': 'Pi déjà associé à un compte'})
            return
        body = {'_user': user, '_userNom': data.get('_userNom') or ''}
        key = ''.join(c for c in str(data.get('apiKey') or '') if c in '0123456789abcdefABCDEF')
        if key:
            body['apiKey'] = key
        if data.get('ssid'):
            body['ssid'] = data['ssid']
            body['password'] = data.get('password') or ''
        r = pi_manager('/claim', body)
        self._send(200, {'ok': bool(r and r.get('ok')), 'error': None if (r and r.get('ok')) else 'échec pi-manager'})

    def log_message(self, fmt, *args):
        pass


if __name__ == '__main__':
    print(f'[ap-server] démarré  device_id={DEVICE_ID}', flush=True)
    HTTPServer(('0.0.0.0', 80), Handler).serve_forever()
