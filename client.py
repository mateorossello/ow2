import asyncio
import socket
import struct
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

HEADER = b"\x00\x00\x00\x03"
DISCOVERY_PORT = 12414
DEFAULT_PANEL_PORT = 12416
HEARTBEAT_INTERVAL = 4.0
WATCHDOG_TIMEOUT = 12.0

MODE_FROM_BYTE = {
    0x00: "armed",
    0x10: "disarmed",
    0x20: "stay",
}
BYTE_FROM_MODE = {v: k for k, v in MODE_FROM_BYTE.items()}

MODE_LABELS = {
    "armed": "Activado",
    "disarmed": "Desactivado",
    "stay": "Estancia",
    "unknown": "Desconocido",
}


def encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def build_frame(cmd: int, payload: bytes = b"", flag: int = 0x00) -> bytes:
    body = bytes([flag]) + struct.pack(">H", cmd) + payload
    return HEADER + encode_varint(len(body)) + body


def parse_frame(raw: bytes) -> tuple[int, int, bytes] | None:
    if len(raw) < 8 or raw[:4] != HEADER:
        return None
    length = 0
    shift = 0
    idx = 4
    while idx < len(raw):
        b = raw[idx]
        idx += 1
        length |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            break
        shift += 7
    else:
        return None
    body = raw[idx : idx + length]
    if len(body) < 3:
        return None
    return body[0], struct.unpack(">H", body[1:3])[0], body[3:]


def get_local_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def discover_panel(timeout: float = 4.0) -> str | None:
    local_ip = get_local_ip()
    if not local_ip:
        return None

    subnet_broadcast = local_ip.rsplit(".", 1)[0] + ".255"
    probe = build_frame(0x0003)
    deadline = time.monotonic() + timeout

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind((local_ip, 0))
        except OSError:
            return None

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None

            sock.settimeout(min(1.0, remaining))
            try:
                sock.sendto(probe, (subnet_broadcast, DISCOVERY_PORT))
                data, (ip, _) = sock.recvfrom(1024)
            except TimeoutError:
                continue
            except OSError:
                return None

            frame = parse_frame(data)
            if frame and frame[1] == 0x0004:
                return ip


def bcd_to_int(b: int) -> int:
    hi, lo = (b >> 4) & 0x0F, b & 0x0F
    if hi <= 9 and lo <= 9:
        return hi * 10 + lo
    return b


class OW2Client:
    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}
        self._writer: asyncio.StreamWriter | None = None
        self._send_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._listeners: list[Callable[[dict[str, Any]], Awaitable[None]]] = []

        self._sn = 10
        self._last_rx = 0.0
        self._in_alarm_pulse = False

        # Estado en vivo expuesto al servidor
        self.panel_host: str | None = None
        self.connected = False
        self.mode = "unknown"
        self.alarm_triggered = False
        self.triggered_zone: int | None = None
        self.triggered_at: str | None = None
        self.panel_history: list[dict[str, Any]] = []
        self.live_events: list[dict[str, Any]] = []
        self.last_update: str | None = None

    def add_listener(self, cb: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._listeners.append(cb)

    def zone_name(self, zone: int | None) -> str:
        if zone is None:
            return ""
        zones = self.config.get("zones", {})
        return zones.get(str(zone), f"Zona {zone}")

    def snapshot(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "mode": self.mode,
            "mode_label": MODE_LABELS.get(self.mode, "Desconocido"),
            "alarm_triggered": self.alarm_triggered,
            "triggered_zone": self.triggered_zone,
            "triggered_zone_name": self.zone_name(self.triggered_zone),
            "triggered_at": self.triggered_at,
            "last_update": self.last_update,
            "live_events": self.live_events[:30],
            "panel_history": self.panel_history,
        }

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._connection_supervisor())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._writer:
            self._writer.close()
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    async def _emit(self, event_type: str = "state") -> None:
        payload = {"type": event_type, "data": self.snapshot()}
        for cb in list(self._listeners):
            try:
                await cb(payload)
            except Exception as e:  # noqa: BLE001
                print(f"[OW2] Error en listener ({e})")

    def _log_live_event(self, detail: str) -> None:
        self.live_events.insert(
            0,
            {
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "detail": detail,
            },
        )
        del self.live_events[50:]

    async def _send_raw(self, frame: bytes) -> None:
        async with self._send_lock:
            if not self._writer or self._writer.is_closing():
                raise ConnectionError("Panel OW2 desconectado")
            self._writer.write(frame)
            await self._writer.drain()

    async def set_mode(self, mode: str) -> None:
        if mode not in BYTE_FROM_MODE:
            raise ValueError(f"Modo inválido: {mode}")
        self._sn += 1
        mode_byte = BYTE_FROM_MODE[mode]
        payload = (
            struct.pack(">I", self._sn)
            + b"\x01\x00\x10\x00\x00"
            + bytes([mode_byte])
            + (b"\x00" * 75)
        )
        await self._send_raw(build_frame(0x0093, payload))

    async def request_status(self) -> None:
        self._sn += 1
        payload = struct.pack(">I", self._sn) + b"\x02"
        await self._send_raw(build_frame(0x0093, payload))

    async def _read_frame(
        self, reader: asyncio.StreamReader
    ) -> tuple[int, int, bytes] | None:
        try:
            hdr = await reader.readexactly(4)
        except asyncio.IncompleteReadError:
            return None
        if hdr != HEADER:
            raise ValueError(f"Header inválido: {hdr.hex()}")

        length = 0
        shift = 0
        while True:
            b = (await reader.readexactly(1))[0]
            length |= (b & 0x7F) << shift
            if (b & 0x80) == 0:
                break
            shift += 7

        if length < 3:
            raise ValueError(f"Frame demasiado corto: {length}")

        body = await reader.readexactly(length)
        return body[0], struct.unpack(">H", body[1:3])[0], body[3:]

    def _parse_history(self, payload: bytes) -> list[dict[str, Any]]:
        items = []
        if len(payload) >= 168:
            for i in range(78, 168, 6):
                ev, yy, mm, dd, hh, mi = payload[i : i + 6]
                if any((ev, yy, mm, dd, hh, mi)):
                    zone = bcd_to_int(ev)
                    items.append(
                        {
                            "zone": zone,
                            "zone_name": self.zone_name(zone),
                            "time": f"20{yy:02x}-{mm:02x}-{dd:02x} {hh:02x}:{mi:02x}",
                        }
                    )
        items.reverse()  # Más reciente primero
        return items

    async def _handle_status(self, payload: bytes) -> None:
        if len(payload) < 169:
            return

        new_mode = MODE_FROM_BYTE.get(payload[0], "unknown")
        zone_raw = payload[76]
        alert_flag = payload[168]
        prev_mode = self.mode

        self.mode = new_mode
        self.panel_history = self._parse_history(payload)
        self.last_update = datetime.now().strftime("%H:%M:%S")

        # Cambio de modo (desde app, servidor o control físico)
        if prev_mode != "unknown" and prev_mode != new_mode:
            label = MODE_LABELS.get(new_mode, new_mode)
            self._log_live_event(f"Modo cambiado a {label}")

        # Al desactivar se limpia cualquier alerta retenida
        if new_mode == "disarmed" and self.alarm_triggered:
            self.alarm_triggered = False
            self.triggered_zone = None
            self.triggered_at = None

        # Detección de disparo en flanco de subida (pulso ~1s en bytes 76 y 168)
        if alert_flag == 0x01 or zone_raw != 0:
            if not self._in_alarm_pulse:
                self._in_alarm_pulse = True
                self.alarm_triggered = True
                self.triggered_zone = zone_raw
                self.triggered_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                custom_name = self.config.get("zones", {}).get(str(zone_raw))
                zone_text = (
                    f"Zona {zone_raw} ({custom_name})"
                    if custom_name
                    else f"Zona {zone_raw}"
                )
                detail = f"¡DISPARO! {zone_text} en modo {MODE_LABELS.get(new_mode, new_mode)}"
                self._log_live_event(detail)
                await self._emit("alarm")
                return
        else:
            self._in_alarm_pulse = False

        await self._emit("state")

    async def _heartbeat_loop(self) -> None:
        ping = build_frame(0x0015)
        while not self._stop_event.is_set():
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            if time.monotonic() - self._last_rx > WATCHDOG_TIMEOUT:
                print("[OW2] Sin respuesta del panel")
                if self._writer:
                    self._writer.close()
                return
            try:
                await self._send_raw(ping)
            except OSError:
                return

    async def _connection_supervisor(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            port = int(self.config.get("panel_port", DEFAULT_PANEL_PORT))
            hb_task: asyncio.Task | None = None

            if not self.panel_host:
                print("[OW2] Buscando panel en la red")
                self.panel_host = await asyncio.to_thread(discover_panel)
                if not self.panel_host:
                    print("[OW2] Panel no encontrado")
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 1.5, 15.0)
                    continue
                print(f"[OW2] Panel encontrado en {self.panel_host}")

            host = self.panel_host

            try:
                print(f"[OW2] Conectando a {host}:{port}")
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=5.0
                )
                self._writer = writer
                self._last_rx = time.monotonic()

                # Pedir passcode automáticamente
                await self._send_raw(build_frame(0x0006))
                pc_frame = await asyncio.wait_for(self._read_frame(reader), timeout=5.0)
                if not pc_frame or pc_frame[1] != 0x0007 or len(pc_frame[2]) < 2:
                    raise ConnectionError(f"No se pudo obtener el passcode: {pc_frame}")

                pc_len = struct.unpack(">H", pc_frame[2][:2])[0]
                passcode = pc_frame[2][2 : 2 + pc_len]
                if not passcode or len(passcode) != pc_len:
                    raise ConnectionError(f"Passcode inválido: {pc_frame}")

                # Login
                login_payload = struct.pack(">H", len(passcode)) + passcode
                await self._send_raw(build_frame(0x0008, login_payload))

                frame = await asyncio.wait_for(self._read_frame(reader), timeout=5.0)
                if (
                    not frame
                    or frame[1] != 0x0009
                    or not frame[2]
                    or frame[2][0] != 0x00
                ):
                    raise ConnectionError(f"Login rechazado: {frame}")

                self.connected = True
                backoff = 2.0
                print("[OW2] Conectado y autenticado")
                self._log_live_event("Conectado al panel OW2")
                await self._emit("state")

                hb_task = asyncio.create_task(self._heartbeat_loop())
                await self.request_status()

                while not self._stop_event.is_set():
                    frame = await self._read_frame(reader)
                    if frame is None:
                        break
                    self._last_rx = time.monotonic()
                    _, cmd, data = frame

                    if cmd == 0x0016:
                        continue
                    elif cmd == 0x0094 and len(data) > 5 and data[4] == 0x03:
                        await self._handle_status(data[5:])
                    elif cmd == 0x0091 and len(data) > 1 and data[0] == 0x04:
                        await self._handle_status(data[1:])

            except asyncio.CancelledError:
                break
            except (OSError, EOFError, ValueError, struct.error) as e:
                print(f"[OW2] Desconectado ({e})")
            finally:
                self._in_alarm_pulse = False
                self.panel_host = None
                if hb_task:
                    hb_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await hb_task
                if self._writer:
                    with suppress(OSError):
                        self._writer.close()
                        await self._writer.wait_closed()
                    self._writer = None
                if self.connected:
                    self.connected = False
                    self._log_live_event("Conexión perdida con el panel OW2")
                    await self._emit("state")

            if not self._stop_event.is_set():
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 15.0)
