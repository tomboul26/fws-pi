# rtl433-forwarder

Reçoit les trames JSON de `rtl_433` sur stdin, les bufférise par capteur, puis les transmet à l'API FWS toutes les `SEND_INTERVAL` secondes.

## Architecture

```
RTL-SDR USB → rtl_433 -F json → stdin → forwarder.py → API FWS (connect.php)
```

`entrypoint.sh` lance la pipeline complète :
```sh
rtl_433 -M time:unix:utc -F json 2>&1 | tee -a /log/log_433.json | python3 -u /app/forwarder.py
```

## Flux de validation des capteurs

À chaque cycle (`SEND_INTERVAL`, défaut 300 s) :

1. **Setup** — heartbeat vers FWS ; les capteurs `pending` sont soumis à validation
2. **Réponse cloud** — `validated` / `rejected` mis à jour dans `data/sensors.json`
3. **Datasend** — température + humidité envoyées pour chaque capteur `validé`

Un nouveau capteur passe en `pending` dès la première réception. La validation est renvoyée si le capteur est en pending depuis moins d'1 min (nouveau) ou plus de 24h (relance).

## Variables d'environnement (fichier `.env`)

| Variable | Description | Défaut |
|---|---|---|
| `API_URL` | URL de `connect.php` sur le serveur FWS | — |
| `API_KEY` | Clé API FWS | — |
| `SEND_INTERVAL` | Intervalle d'envoi en secondes (modifiable dynamiquement par le serveur) | `300` |
| `SEND_DEBUG` | `1` = envoie les logs vers le cloud FWS (modifiable dynamiquement par le serveur) | `0` |
| `FORWARDER_ID` | ID forwarder (optionnel, généré sinon) | auto |

## Volumes

| Chemin conteneur | Description |
|---|---|
| `/app/forwarder.py` | Script principal (`:ro`, mis à jour par OTA) |
| `/data` | Données persistantes : `sensors.json`, `send_debug.txt` |
| `/pi-data` | Config partagée avec pi-manager (`:ro`) — fournit `_user` |
| `/log` | Log brut rtl_433 (`log_433.json`) |

## Commandes

```bash
# Premier lancement
docker compose up -d --build

# Rebuild après modification du Dockerfile
docker compose down && docker compose up -d --build

# Logs en direct
docker compose logs -f rtl433-forwarder

# Logs depuis maintenant (ignorer l'historique)
docker compose logs --tail 0 -f rtl433-forwarder
```

## Dépendances

- Image de base : `hertzg/rtl_433:latest` + `python3`
- Dongle RTL-SDR (R820T ou compatible) monté via `/dev/bus/usb`
- Accès réseau hôte (`network_mode: host`)

## Logs Docker

Limités à 10 Mo × 3 fichiers avec rotation automatique. Les trames brutes rtl_433 sont aussi archivées dans `/log/log_433.json` (volume monté sur l'hôte).

## OTA

Le script `forwarder.py` est mis à jour automatiquement par **pi-manager** quand une nouvelle version est disponible dans la configuration `deviceType` du cloud FWS. Le conteneur est redémarré automatiquement après la mise à jour.

Version actuelle : voir `__version__` en tête de `forwarder.py`.
