# rtl433-forwarder

Forwards 433 MHz sensor data (temperature/humidity) to a [FWS](https://github.com/tomboul/fws) server via HTTP.

Uses [hertzg/rtl_433](https://github.com/hertzg/rtl_433_docker) as base image — no host installation required.

## Requirements

- Docker + Docker Compose
- RTL-SDR dongle (R820T or compatible)
- A running FWS instance

## Installation

```bash
git clone https://github.com/tomboul/rtl433-forwarder.git
cd rtl433-forwarder
cp .env.example .env
# Edit .env with your FWS server URL and API token
nano .env
docker-compose up -d
```

## Configuration

| Variable        | Description                                      | Default |
|-----------------|--------------------------------------------------|---------|
| `API_URL`       | URL of your FWS `connect.php` endpoint           | —       |
| `API_TOKEN`     | FWS API token                                    | —       |
| `SEND_INTERVAL` | Send interval in seconds                         | `300`   |
| `API_USER`      | FWS username to attach sensors to (optional)     | —       |

## How it works

`rtl_433` captures 433 MHz radio signals and outputs JSON to stdout.
The Python forwarder reads that stream, buffers readings by sensor, and sends
them every `SEND_INTERVAL` seconds. Sensors without temperature data are silently ignored.

Supported sensor fields: `temperature_C`, `temperature_F`, `humidity`, `battery_ok`.
