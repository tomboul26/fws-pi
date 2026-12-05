# Préparation carte SD — Raspberry Pi FWS

Installation automatique du pi-manager sur un Raspberry Pi au premier démarrage.  
Aucune connexion SSH requise.

## Matériel requis

- Raspberry Pi 3B+ ou supérieur (WiFi intégré)
- Carte SD ≥ 16 Go
- Câble Ethernet (optionnel — le Pi peut aussi se configurer en mode WiFi AP)
- Dongle RTL-SDR (optionnel, pour le forwarder 433 MHz)

## Étape 1 — Flasher la carte SD

Utiliser **Raspberry Pi Imager** :

1. Image : **Raspberry Pi OS Lite 64-bit** (sans bureau)
2. Cliquer sur **Options avancées** et configurer :
   - Nom d'hôte : `pi-fws` (ou au choix)
   - Activer SSH avec mot de passe (utile pour le débogage)
   - Utilisateur : `tomboul` / mot de passe au choix
   - WiFi : **laisser vide**
3. Flasher sur la carte SD

## Étape 2 — Injecter le bootstrap FWS

Réinsérer la carte SD dans le PC. La partition `bootfs` (FAT32) apparaît comme un lecteur.

Dans le dossier `P:\weatherStation\pi-setup\`, double-cliquer sur **`copy-userdata.bat`**.

Le script :
- Détecte automatiquement la lettre de lecteur de la partition `bootfs`
- Extrait le hash du mot de passe généré par Pi Imager
- Remplace `user-data` sur la carte SD par notre template cloud-init

Le template intègre `fws-bootstrap.py` en base64 et crée un service systemd `fws-bootstrap` qui s'exécute au premier démarrage.

## Étape 3 — Premier boot

Insérer la carte SD dans le Pi et l'alimenter.

**Mode Ethernet** (câble branché) :
- Internet détecté → téléchargement et exécution de `setup.sh` automatiquement
- Durée : 5–10 min (installation Docker + build image pi-manager)

**Mode WiFi** (pas de câble) :
- Le Pi crée un point d'accès WiFi : **`tomboul pi-manager pi-XXXXXXXX`**  
  (le suffixe est dérivé du numéro de série CPU du Pi)
- Se connecter à ce réseau depuis un téléphone ou PC
- Ouvrir **`http://192.168.1.1`** dans un navigateur
- Choisir le réseau WiFi, saisir le mot de passe → le Pi se connecte et lance `setup.sh`

Le log d'installation est écrit sur la partition `bootfs` (lisible depuis Windows) :  
`[lecteur]:\fws-setup.log`

## Ce que fait `setup.sh`

Exécuté sur le Pi via `curl | bash` après sa première connection au serveur FWS.

1. Installation de Docker
2. Création des répertoires (`~/forwarders/pi-manager/`, `rtl433-forwarder/`, `tuya-forwarder/`)
3. Téléchargement de `pi-manager.py`, `Dockerfile` et fichiers forwarders directement depuis `https://fws.tomboul.com/pi-manager/`, `rtl433-forwarder/`, `tuya-forwarder/`
4. Création des fichiers `docker-compose.yml` et `.env` — chaque forwarder monte ses données dans son propre répertoire `data/` (`./data:/data`)
5. Build et démarrage du **pi-manager uniquement**

Les forwarders ne démarrent **pas** automatiquement — l'utilisateur les active depuis l'app FWS.

Les logs Docker sont limités à 10 Mo × 3 fichiers par conteneur (rotation automatique) pour préserver la carte SD.

## Étape 4 — Association depuis l'app FWS

Une fois l'installation terminée, le pi-manager écoute sur le port 7788.

1. Ouvrir l'app FWS → **Ajouter appareil → Pi Manager**
2. Entrer l'IP du Pi (ou `pi-fws.local`)
3. Cliquer **Associer**

## Étape 5 — Démarrer les forwarders depuis l'app

Dans la fiche du Pi Manager :

- **Démarrer RTL433** — si un dongle RTL-SDR est branché en USB
- **Démarrer Tuya** — si des prises Tuya sont présentes sur le réseau

Premier démarrage : ~2 minutes (build Docker de l'image).  
Les conteneurs démarrés redémarreront automatiquement à chaque reboot (`restart: unless-stopped`).

## Mise à jour OTA

`pi-manager.py` et les `forwarder.py` (rtl433, tuya) sont mis à jour automatiquement par le pi-manager.

**Mécanisme :** la table `deviceType` du cloud contient un champ `json` avec les URLs et versions :

```json
{
  "ota": {
    "pi":     { "version": "1.0", "bin": "https://fws.tomboul.com/pi-manager/pi-manager.py" },
    "tuya":   { "version": "1.1", "bin": "https://fws.tomboul.com/tuya-forwarder/forwarder.py" },
    "rtl433": { "version": "1.1", "bin": "https://fws.tomboul.com/rtl433-forwarder/forwarder.py" }
  }
}
```

Les URLs pointent directement vers les fichiers sources (pas de répertoire `ota/` séparé).

**Pour déclencher une mise à jour :** modifier le numéro de version dans la table `deviceType` via le superadmin. Le pi-manager compare sa version locale et télécharge le `.bin` si une version plus récente est disponible.

**Périmètre OTA :** uniquement les scripts Python (`.py`). Les `Dockerfile` ne sont pas mis à jour par OTA — ils sont téléchargés une seule fois lors de l'installation initiale par `setup.sh`.

## Ports réseau utilisés

| Port | Service |
|---|---|
| 22 | SSH (maintenance) |
| 7788 | Pi-manager (GET /info, POST /claim, GET /status) |
| 6668/6667 | Tuya LAN (sortant) |

## Fichiers de ce dossier

| Fichier | Rôle |
|---|---|
| `copy-userdata.bat` | Lance `copy-userdata.ps1` |
| `copy-userdata.ps1` | Détecte la carte SD et injecte le cloud-init |
| `user-data-template.yaml` | Template cloud-init avec `fws-bootstrap.py` encodé en base64 |
| `fws-bootstrap.py` | Script de premier boot : AP WiFi + formulaire + lancement `setup.sh` |
| `setup.sh` | Script d'installation hébergé sur le serveur FWS |
| `install.sh` | Alternative SSH : installation manuelle après connexion Ethernet |
