import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from client import OW2Client

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATIC_DIR = BASE_DIR / "static"


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


config = load_config()
client = OW2Client(config)
ws_clients: set[WebSocket] = set()


async def broadcast(message: dict[str, Any]) -> None:
    dead: list[WebSocket] = []
    for ws in list(ws_clients):
        try:
            await ws.send_json(message)
        except (WebSocketDisconnect, RuntimeError, OSError):
            dead.append(ws)
    for ws in dead:
        ws_clients.discard(ws)


client.add_listener(broadcast)


@asynccontextmanager
async def lifespan(_: FastAPI):
    client.start()
    yield
    await client.stop()


app = FastAPI(title="OW2 Local Server", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ModeRequest(BaseModel):
    mode: str  # "armed" | "disarmed" | "stay"


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.json")
async def manifest():
    return JSONResponse(
        {
            "name": "OW2",
            "short_name": "OW2",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0f172a",
            "theme_color": "#0f172a",
        }
    )


@app.get("/api/state")
async def get_state():
    return client.snapshot()


@app.post("/api/mode")
async def change_mode(req: ModeRequest):
    try:
        await client.set_mode(req.mode)
        return {"ok": True, "requested": req.mode}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    try:
        with suppress(WebSocketDisconnect):
            await ws.send_json({"type": "state", "data": client.snapshot()})
            while True:
                await ws.receive_text()  # Mantiene la conexión abierta
    finally:
        ws_clients.discard(ws)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
