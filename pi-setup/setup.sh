#!/bin/bash
# Installation FWS Pi Manager
# Téléchargé et exécuté automatiquement par fws-bootstrap.py au premier boot.
# Usage direct : curl -fsSL https://fws.tomboul.com/pi-setup/setup.sh | sudo bash
#
# Aucun secret ici : le Pi reçoit la clé API du compte à son association depuis l'app FWS
# (pi-manager → /pi-data/config.json, partagé avec les forwarders), et la passerelle Tuya
# reçoit le compte Tuya Cloud du foyer depuis FWS.

set -e
exec >> /boot/firmware/fws-setup.log 2>&1

USER_NAME=tomboul
BASE_DIR="/home/$USER_NAME/forwarders"
BASE_URL="https://fws.tomboul.com"

echo "=== [1/5] Installation Docker ==="
if ! command -v docker &>/dev/null; then
    curl -fsSL https://get.docker.com | sh
    usermod -aG docker "$USER_NAME"
fi
systemctl enable --now docker

echo "=== [2/5] Création répertoires ==="
mkdir -p "$BASE_DIR/pi-manager/data"
mkdir -p "$BASE_DIR/rtl433-forwarder/data"
mkdir -p "$BASE_DIR/rtl433-forwarder/log"
mkdir -p "$BASE_DIR/tuya-forwarder/data"

echo "=== [3/5] Téléchargement pi-manager ==="
curl -fsSL "$BASE_URL/pi-manager/pi-manager.py" -o "$BASE_DIR/pi-manager/pi-manager.py"
curl -fsSL "$BASE_URL/pi-manager/Dockerfile"    -o "$BASE_DIR/pi-manager/Dockerfile"

cat > "$BASE_DIR/pi-manager/docker-compose.yml" << 'YAML'
services:
  pi-manager:
    build: .
    privileged: true
    network_mode: host
    volumes:
      - ./pi-manager.py:/app/pi-manager.py:ro
      - ./data:/pi-data
      - /var/run/docker.sock:/var/run/docker.sock
      - /run/dbus:/run/dbus
      - /home/tomboul/forwarders:/forwarders
    environment:
      API_URL:          https://fws.tomboul.com/connect.php
      SEND_INTERVAL:    "300"
      TUYA_CONTAINER:   tuya-forwarder-1
      RTL433_CONTAINER: rtl433-forwarder-1
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
YAML

echo "=== [4/5] Téléchargement fichiers forwarders ==="
curl -fsSL "$BASE_URL/rtl433-forwarder/forwarder.py"  -o "$BASE_DIR/rtl433-forwarder/forwarder.py"
curl -fsSL "$BASE_URL/rtl433-forwarder/Dockerfile"    -o "$BASE_DIR/rtl433-forwarder/Dockerfile"
curl -fsSL "$BASE_URL/rtl433-forwarder/entrypoint.sh" -o "$BASE_DIR/rtl433-forwarder/entrypoint.sh"
chmod +x "$BASE_DIR/rtl433-forwarder/entrypoint.sh"

curl -fsSL "$BASE_URL/tuya-forwarder/forwarder.py"    -o "$BASE_DIR/tuya-forwarder/forwarder.py"
curl -fsSL "$BASE_URL/tuya-forwarder/Dockerfile"      -o "$BASE_DIR/tuya-forwarder/Dockerfile"

cat > "$BASE_DIR/rtl433-forwarder/.env" << 'ENV'
API_URL=https://fws.tomboul.com/connect.php
SEND_INTERVAL=300
ENV

cat > "$BASE_DIR/rtl433-forwarder/docker-compose.yml" << 'YAML'
services:
  rtl433-forwarder:
    build: .
    privileged: true
    devices:
      - /dev/bus/usb
    env_file:
      - .env
    volumes:
      - ./log:/log
      - ./data:/data
      - ./forwarder.py:/app/forwarder.py:ro
      - ../pi-manager/data:/pi-data:ro
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
YAML

cat > "$BASE_DIR/tuya-forwarder/docker-compose.yml" << 'YAML'
services:
  tuya-forwarder:
    build: .
    network_mode: host
    volumes:
      - ./forwarder.py:/app/forwarder.py:ro
      - ./data:/data
      - ../pi-manager/data:/pi-data:ro
    environment:
      API_URL:        https://fws.tomboul.com/connect.php
      SEND_INTERVAL:  "60"
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
YAML

[ -f "$BASE_DIR/tuya-forwarder/data/devices.json" ] || echo '[]' > "$BASE_DIR/tuya-forwarder/data/devices.json"

if [ -f /boot/firmware/fws-device-id.txt ]; then
    cp /boot/firmware/fws-device-id.txt "$BASE_DIR/device_id.txt"
fi

chown -R "$USER_NAME:$USER_NAME" "$BASE_DIR"

echo "=== [5/5] Build et démarrage pi-manager ==="
cd "$BASE_DIR/pi-manager"
sudo -u "$USER_NAME" docker compose up -d --build

echo ""
echo "=== Installation terminée ==="
echo "Pi-manager écoute sur le port 7788."
echo "Ouvrez l'app FWS pour associer ce Raspberry Pi."
echo "Les forwarders (RTL433, Tuya) se démarrent depuis l'app."
