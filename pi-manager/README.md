# pi-manager

Orchestrateur Docker tournant sur Raspberry Pi. Gère le cycle de vie des forwarders (tuya, rtl433), assure leur mise à jour OTA, et sert de point d'association (claim) à l'application FWS.

## Rôle

```
Cloud FWS ←→ pi-manager ←→ Docker API → tuya-forwarder / rtl433-forwarder
                  ↓
           /pi-data/config.json  (partagé en lecture avec les forwarders)
```

- Heartbeat cloud toutes les `SEND_INTERVAL` secondes
- Mise à jour OTA des forwarders et de lui-même depuis les URLs du cloud
- Partage `_user` avec les forwarders via `/pi-data/config.json`
- Serveur HTTP de claim sur le port `CLAIM_PORT`

## Variables d'environnement (`docker-compose.yml`)

| Variable | Défaut | Description |
|---|---|---|
| `API_URL` | — | URL de `connect.php` sur le serveur FWS |
| `API_TOKEN` | — | Token d'authentification FWS |
| `SEND_INTERVAL` | `300` | Intervalle heartbeat en secondes |
| `CLAIM_PORT` | `7788` | Port du serveur HTTP de claim |
| `FORWARDERS_DIR` | `/forwarders` | Racine des scripts forwarder (volume hôte) |
| `TUYA_CONTAINER` | `tuya-forwarder-1` | Nom du conteneur tuya |
| `RTL433_CONTAINER` | `rtl433-forwarder-1` | Nom du conteneur rtl433 |

## Volumes

| Chemin conteneur | Source hôte | Description |
|---|---|---|
| `/app/pi-manager.py` | `./pi-manager.py` | Script principal (`:ro`, mis à jour par self-OTA) |
| `/pi-data` | `./data` | `config.json` — `_id`, `_user`, `versions`, config WiFi |
| `/var/run/docker.sock` | hôte | API Docker (restart des conteneurs) |
| `/run/dbus` | hôte | Nécessaire pour nmcli (WiFi) |
| `/forwarders` | `/home/tomboul/forwarders` | Scripts des forwarders (OTA) |

## Premier lancement — association (claim)

Sans `_user` dans `data/config.json`, le pi-manager attend d'être associé à un compte FWS.

Depuis l'app FWS : **Menu → Ajouter appareil → Pi Manager** → saisir l'IP du Pi → Associer.

Le serveur HTTP de claim expose :

| Endpoint | Description |
|---|---|
| `GET /info` | `{id, type, claimed, connection, ssid, ip}` |
| `GET /status` | `{id, _user, _userNom, connection, ssid, ip, versions}` |
| `POST /claim` | `{"_user": N, "_userNom": "...", "ssid": "...", "password": "..."}` |

## OTA

La configuration OTA est stockée dans la colonne `info` du `deviceType` `pi` (table `deviceType` du cloud FWS) :

```json
{
  "ota": {
    "pi":     { "version": "1.1", "bin": "https://exemple.com/pi-manager/pi-manager.py" },
    "tuya":   { "version": "1.1", "bin": "https://exemple.com/tuya-forwarder/forwarder.py" },
    "rtl433": { "version": "1.1", "bin": "https://exemple.com/rtl433-forwarder/forwarder.py" }
  }
}
```

À chaque setup, si `cloud_version != version_installée` et qu'une URL `bin` est fournie :

1. Téléchargement du script depuis `bin`
2. Remplacement du fichier dans `/forwarders/`
3. `docker restart` du conteneur concerné
4. Mise à jour de `data/config.json` (`versions.tuya` / `versions.rtl433`)

Pour le pi-manager lui-même : `os.execv()` redémarre le processus en place.

## Commandes distantes (depuis l'app FWS)

Via la fiche appareil Pi Manager → boutons Redémarrer :

| Commande | Effet |
|---|---|
| `restart_rtl433` | `docker restart rtl433-forwarder-1` |
| `restart_tuya` | `docker restart tuya-forwarder-1` |

La commande est stockée dans `pendingConfig` du device et exécutée au prochain cycle heartbeat (max `SEND_INTERVAL` secondes).

## Commandes

```bash
# Lancement
docker compose up -d

# Logs en direct
docker compose logs -f pi-manager

# Arrêt propre
docker compose down
```

## `data/config.json`

Fichier de configuration persisté, partagé en lecture avec les forwarders :

```json
{
  "_id":        "pi-xxxxxxxx",
  "_user":      1,
  "_userNom":   "Nom",
  "connection": "wifi",
  "ssid":       "nom-du-réseau",
  "password":   "mot-de-passe",
  "versions": {
    "tuya":   "1.1",
    "rtl433": "1.1"
  }
}
```

Version actuelle : voir `__version__` en tête de `pi-manager.py`.
