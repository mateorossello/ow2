# OW2

Project - Local Controller and Web Monitor for Kerui W2 Alarm Panel

## Overview

Local, cloud-free controller and web interface for a Kerui W2 alarm panel. The application communicates directly with the panel over the local area network (LAN) using the Gizwits binary protocol, removing the need for the official cloud service.

The server operates with zero configuration by default: it automatically discovers the panel on the local subnet via UDP broadcast, retrieves the passcode over TCP, and maintains a persistent connection with heartbeat monitoring and automatic reconnection.

This project is designed to run on a trusted local network and does not implement built-in user authentication. Remote access from outside the home network should be handled through a private VPN or authenticated tunnel rather than exposing the port directly to the internet.

## Features

- Direct local LAN communication with the Kerui W2 panel over TCP (Gizwits binary protocol).
- Zero-config setup with automatic UDP subnet discovery (`12414`) and automatic passcode retrieval (`0x0006` and `0x0007`).
- Persistent connection supervisor with heartbeat (`4s`), watchdog timeout (`12s`), and exponential backoff reconnection.
- Real-time alarm mode control (`armed`, `stay`, `disarmed`).
- Live alarm trigger detection with audio alert and retained alert banner until disarmed.
- Live event log and panel internal history viewer (BCD timestamp decoding).
- Real-time state synchronization across connected clients via WebSockets.
- Responsive mobile-friendly web interface with PWA manifest support.

## Project structure

The project is organized into a lightweight Python backend and a static web frontend:

- **Backend:**
  - `client.py`: Asynchronous TCP/UDP client implementing Gizwits discovery, authentication, heartbeat, status parsing, and command dispatch.
  - `server.py`: FastAPI application exposing the REST API, WebSocket endpoint, and static frontend files.
- **Frontend (`static/`):**
  - `index.html`: Single-page web interface layout.
  - `app.js`: WebSocket client, live state rendering, tab navigation, and mode control actions.
  - `styles.css`: Dark-mode responsive styling.

## How to get started

To run the project, you need **Python 3.11+** on a machine connected to the same local network as the Kerui W2 panel.

1. Create and activate a virtual environment:

```bash
python -m venv .venv
```

Windows (PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
```

Linux or macOS:

```bash
source .venv/bin/activate
```

2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Start the server:

```bash
python server.py
```

4. Open `http://localhost:8000` (or `http://<server-lan-ip>:8000` from another device on the same network).

### Optional configuration

No configuration file is required. If you want to assign custom names to alarm zones or override the default TCP port (`12416`), create a `config.json` file in the project root:

```json
{
  "panel_port": 12416,
  "zones": {
    "1": "Front Door",
    "2": "Living Room"
  }
}
```

## API endpoints

### State and control

- **GET /api/state**

  Get the current snapshot of the panel state, connection status, active alarm info, live events, and panel history.

- **POST /api/mode**

  Change the alarm panel mode. Accepted values: `armed`, `stay`, `disarmed`.

  ```json
  {
    "mode": "armed"
  }
  ```

### Real-time

- **WS /ws**

  WebSocket endpoint that pushes the initial state on connect and broadcasts real-time state updates and alarm triggers (`state` and `alarm` events).

### Web app

- **GET /**

  Serves the web interface.

- **GET /manifest.json**

  Serves the web application manifest.

## Technologies used

### Backend

- **Language:** Python
- **Framework:** FastAPI
- **ASGI server:** Uvicorn
- **Networking:** `asyncio`, `socket`, WebSockets

### Frontend

- **Language:** JavaScript
- **Styling:** CSS
- **Markup:** HTML
- **APIs:** WebSocket API, Fetch API, Web Audio API

### General

- **Version control:** Git
