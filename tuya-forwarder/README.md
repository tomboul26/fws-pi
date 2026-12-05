# tuya-forwarder

Passerelle Docker entre les prises connectées Tuya et l'API FWS (`connect.php`).  
Lit l'état de chaque prise via le réseau local (LAN) en priorité, avec fallback sur le cloud Tuya si la prise est injoignable localement.

## Architecture

```
[Prises Tuya LAN / cloud Tuya] → forwarder.py → connect.php (FWS)
```

À chaque cycle (`SEND_INTERVAL`, défaut 60 s) :

1. **Setup** — heartbeat vers FWS, reçoit d'éventuelles commandes (`refresh`)
2. **Poll** — pour chaque prise :
   - tentative locale (port 6668, timeout 1 s)
   - fallback cloud Tuya si la prise ne répond pas localement
3. **Datasend** — envoie `switch`, `voltage`, `current`, `power`, `energy` vers FWS

## Variables d'environnement (`docker-compose.yml`)

| Variable | Défaut | Description |
|---|---|---|
| `API_URL` | — | URL de `connect.php` sur le serveur FWS |
| `API_TOKEN` | — | Token d'authentification FWS |
| `TUYA_API_KEY` | — | Clé API Tuya Cloud |
| `TUYA_API_SECRET` | — | Secret API Tuya Cloud |
| `TUYA_REGION` | `eu` | Région Tuya (`eu`, `us`, `cn`, `in`) |
| `SEND_INTERVAL` | `60` | Intervalle d'envoi en secondes (modifiable dynamiquement par le serveur) |
| `DEVICES_FILE` | `/data/devices.json` | Chemin du fichier des prises |
| `SEND_DEBUG` | `0` | `1` = envoie les logs vers le cloud FWS (modifiable dynamiquement par le serveur) |
| `FORWARDER_ID` | auto | ID unique (persisté dans `/data/state.json` si absent) |

## Volumes

| Chemin conteneur | Description |
|---|---|
| `/app/forwarder.py` | Script principal (`:ro`, mis à jour par OTA) |
| `/data` | Données persistantes : `devices.json`, `state.json`, `send_debug.txt` |
| `/pi-data` | Config partagée avec pi-manager (`:ro`) — fournit `_user` |

## Premier lancement — découverte des prises

`devices.json` est initialisé vide (`[]`) par `setup.sh` dans `tuya-forwarder/data/`. Il faut lancer un `--refresh` pour le remplir :

```bash
# Récupérer la liste des prises depuis le cloud Tuya et scanner les IP locales
docker compose run --rm tuya-forwarder --refresh
docker compose restart
```

Ou depuis l'app FWS : commande `refresh` envoyée au cycle suivant via le bouton dans la fiche appareil.

Séquence de découverte :

1. **UDP broadcast** `tinytuya.deviceScan()` (peut échouer si Ethernet et WiFi sont sur des sous-réseaux séparés)
2. **Scan TCP** ports 6668/6667 sur le subnet local + 192.168.1.x (50 connexions parallèles, timeout 0,5 s)
3. **Identification** de chaque IP trouvée par appel `status()` tinytuya

Les prises sans port 6668 accessible restent en fallback cloud.

## Structure de `devices.json`

Généré par `--refresh`. Chaque entrée contient au minimum :

```json
{
  "id":        "bfXXXXXXXXXXXXXXXXXX",
  "name":      "Nom de la prise",
  "ip":        "192.168.0.20",
  "local_key": "clé locale",
  "version":   "3.3"
}
```

## Commandes

```bash
# Lancement
docker compose up -d

# Logs en direct
docker compose logs -f

# Forcer le refresh des prises
docker compose run --rm tuya-forwarder --refresh
docker compose restart

# Arrêt propre
docker compose down
```

## Données envoyées par prise

| Champ | Source locale (dps) | Source cloud |
|---|---|---|
| `switch` | dps `1` | `switch_1` |
| `current` | dps `18` (mA) | `cur_current` |
| `power` | dps `19` / 10 (W) | `cur_power` / 10 |
| `voltage` | dps `20` / 10 (V) | `cur_voltage` / 10 |
| `energy` | dps `17` / 1000 (kWh) | `add_ele` / 1000 |

## Logs Docker

Limités à 10 Mo × 3 fichiers avec rotation automatique (configurer dans `docker-compose.yml`). Les logs en direct :

```bash
docker compose logs -f
# ou depuis le dernier redémarrage :
docker compose logs --tail 0 -f
```

## OTA

Le script `forwarder.py` est mis à jour automatiquement par **pi-manager** quand une nouvelle version est disponible dans la configuration `deviceType` du cloud FWS. Le conteneur est redémarré automatiquement après la mise à jour.

Version actuelle : voir `__version__` en tête de `forwarder.py`.
