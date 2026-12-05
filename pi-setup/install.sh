#!/bin/bash
# Installation FWS sur Raspberry Pi
# À lancer en SSH après le premier boot :
#   sudo bash /boot/firmware/fws/install.sh

set -e

FWS_SRC=/boot/firmware/fws
FWS_DIR=/home/tomboul/forwarders
USER=tomboul

echo "=== Installation FWS ==="

# ─── Docker ───────────────────────────────────────────────────────────────────
if ! command -v docker &>/dev/null; then
    echo ">>> Installation Docker..."
    curl -fsSL https://get.docker.com | sh
    usermod -aG docker $USER
    echo ">>> Docker installé."
else
    echo ">>> Docker déjà présent."
fi

# ─── Structure de répertoires ─────────────────────────────────────────────────
echo ">>> Création des répertoires..."
mkdir -p $FWS_DIR/pi-manager/data
mkdir -p $FWS_DIR/rtl433-forwarder/data
mkdir -p $FWS_DIR/rtl433-forwarder/log
mkdir -p $FWS_DIR/tuya-forwarder/data
mkdir -p $FWS_DIR/smartPlug

# ─── Copie des fichiers depuis la carte SD ────────────────────────────────────
echo ">>> Copie des fichiers..."
cp -v $FWS_SRC/pi-manager/pi-manager.py      $FWS_DIR/pi-manager/
cp -v $FWS_SRC/pi-manager/Dockerfile          $FWS_DIR/pi-manager/
cp -v $FWS_SRC/pi-manager/docker-compose.yml  $FWS_DIR/pi-manager/

cp -v $FWS_SRC/rtl433-forwarder/forwarder.py     $FWS_DIR/rtl433-forwarder/
cp -v $FWS_SRC/rtl433-forwarder/Dockerfile        $FWS_DIR/rtl433-forwarder/
cp -v $FWS_SRC/rtl433-forwarder/docker-compose.yml $FWS_DIR/rtl433-forwarder/
cp -v $FWS_SRC/rtl433-forwarder/entrypoint.sh     $FWS_DIR/rtl433-forwarder/
cp -v $FWS_SRC/rtl433-forwarder/.env              $FWS_DIR/rtl433-forwarder/

cp -v $FWS_SRC/tuya-forwarder/forwarder.py      $FWS_DIR/tuya-forwarder/
cp -v $FWS_SRC/tuya-forwarder/Dockerfile         $FWS_DIR/tuya-forwarder/
cp -v $FWS_SRC/tuya-forwarder/docker-compose.yml $FWS_DIR/tuya-forwarder/

# devices.json vide si absent
[ -f $FWS_DIR/smartPlug/devices.json ] || echo '[]' > $FWS_DIR/smartPlug/devices.json

# ─── Permissions ──────────────────────────────────────────────────────────────
chown -R $USER:$USER $FWS_DIR
chmod +x $FWS_DIR/rtl433-forwarder/entrypoint.sh

# ─── Démarrage du pi-manager ──────────────────────────────────────────────────
echo ">>> Build et démarrage du pi-manager..."
cd $FWS_DIR/pi-manager
sudo -u $USER docker compose up -d --build

echo ""
echo "=== Installation terminée ==="
echo "Le pi-manager écoute sur le port 7788."
echo "Ouvrez l'app FWS pour associer ce Raspberry Pi."
echo "Les forwarders (RTL433, Tuya) se démarrent ensuite depuis l'app."
