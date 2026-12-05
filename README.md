# FWS — Pi Manager et passerelles (Raspberry Pi)

Logiciel du **Pi FWS** : un Raspberry Pi qui relie la maison au service domotique FWS
(températures, humidité, prises connectées, pilotage de chaudière).

| Dossier | Rôle |
|---|---|
| [`pi-setup/`](pi-setup/) | Installation automatique d'un Raspberry Pi vide (premier démarrage, point d'accès WiFi de configuration) |
| [`pi-manager/`](pi-manager/) | Service principal : association au compte FWS, commandes, mises à jour, surveillance du réseau |
| [`rtl433-forwarder/`](rtl433-forwarder/) | Passerelle radio 433 MHz : dongle RTL-SDR + rtl_433 → capteurs de température / humidité |
| [`tuya-forwarder/`](tuya-forwarder/) | Passerelle Tuya : état, consommation et commande des prises connectées |

## Installation rapide

1. Flasher **Raspberry Pi OS Lite 64-bit** avec Raspberry Pi Imager (nom d'hôte, SSH, utilisateur ; WiFi vide).
2. Réinsérer la carte SD et lancer `pi-setup/copy-userdata.bat` (Windows) : le premier démarrage installera tout.
3. Démarrer le Pi (dongle RTL-SDR branché). Sans câble Ethernet, se connecter au WiFi « tomboul pi-manager … »
   et ouvrir `http://192.168.1.1` pour choisir le WiFi de la maison.
4. Dans l'application FWS : **Ajouter appareil** → Pi Manager → **Associer à mon compte**.
5. Dans « Vos appareils » → Pi Manager : **Démarrer RTL433** et/ou **Démarrer Tuya**.

Détails : [`pi-setup/README.md`](pi-setup/README.md).

## Sécurité

Aucun secret n'est stocké dans ce dépôt ni dans l'installation :

- le Pi reçoit la **clé API** du compte au moment de son association depuis l'application FWS
  (`pi-manager` → `/pi-data/config.json`, partagé en lecture seule avec les passerelles) ;
- la passerelle Tuya reçoit le **compte Tuya Cloud** du foyer depuis FWS (saisi par le responsable dans
  « Mon foyer »), uniquement lorsqu'elle s'identifie avec cette clé.

Ne commitez jamais de fichier `.env` ni de `docker-compose.yml` contenant des clés.
