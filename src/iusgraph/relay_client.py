"""Cliente WebSocket para conectar IusGraph MCP local al relay HTTPS permanente.

Compatible con el protocolo de `spij-mcp-relay` (`/connect` WebSocket <-> `/u/<id>/mcp` Streamable HTTP).
Guarda `{id, secret}` en `~/.iusgraph/relay.json` para que la URL fija nunca cambie entre reinicios.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_RELAY_URL = os.environ.get("IUSGRAPH_RELAY_URL", "https://mcp.iusgraph.dariomorales.com")
PING_INTERVAL_SECONDS = 25.0
WS_PING_INTERVAL = 20.0
WS_PING_TIMEOUT = 20.0
MAX_CONCURRENT_REQUESTS = 16


def default_identity_path() -> Path:
    return Path.home() / ".iusgraph" / "relay.json"


def load_or_create_identity(path: Path | None = None) -> dict[str, str]:
    target = path or default_identity_path()
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if data.get("id") and data.get("secret"):
                return {"id": str(data["id"]), "secret": str(data["secret"])}
        except Exception:
            pass

    raw_id = base64.urlsafe_b64encode(secrets.token_bytes(12)).decode("ascii").rstrip("=")
    identity = {
        "id": raw_id,
        "secret": secrets.token_hex(24),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(identity, indent=2), encoding="utf-8")
    return identity


def normalize_relay_urls(relay_url: str) -> tuple[str, str]:
    base = (relay_url or DEFAULT_RELAY_URL).strip().rstrip("/")
    if base.lower().startswith("wss://"):
        http_base = "https://" + base[6:]
        ws_base = base
    elif base.lower().startswith("ws://"):
        http_base = "http://" + base[5:]
        ws_base = base
    elif base.lower().startswith("https://"):
        http_base = base
        ws_base = "wss://" + base[8:]
    elif base.lower().startswith("http://"):
        http_base = base
        ws_base = "ws://" + base[7:]
    else:
        http_base = "https://" + base
        ws_base = "wss://" + base
    return http_base, f"{ws_base}/connect"


def _forward_local_http(local_mcp_url: str, method: str, headers: dict[str, str], body: str | None) -> dict[str, Any]:
    data = body.encode("utf-8") if body is not None and method.upper() not in ("GET", "HEAD") else None
    req_headers = {k: v for k, v in (headers or {}).items() if k.lower() != "host"}
    req = urllib.request.Request(local_mcp_url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=85) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
            resp_headers: dict[str, str] = {}
            ct = resp.headers.get("Content-Type")
            if ct:
                resp_headers["content-type"] = ct
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                resp_headers["mcp-session-id"] = sid
            return {
                "status": resp.status,
                "headers": resp_headers,
                "body": resp_body,
            }
    except urllib.error.HTTPError as exc:
        resp_body = exc.read().decode("utf-8", errors="replace")
        resp_headers = {}
        ct = exc.headers.get("Content-Type") if exc.headers else None
        if ct:
            resp_headers["content-type"] = ct
        sid = exc.headers.get("Mcp-Session-Id") if exc.headers else None
        if sid:
            resp_headers["mcp-session-id"] = sid
        return {
            "status": exc.code,
            "headers": resp_headers,
            "body": resp_body,
        }
    except Exception as exc:
        return {
            "status": 502,
            "headers": {"content-type": "application/json; charset=utf-8"},
            "body": json.dumps(
                {
                    "jsonrpc": "2.0",
                    "error": {"code": -32603, "message": f"Error local IusGraph MCP: {exc}"},
                    "id": None,
                },
                ensure_ascii=False,
            ),
        }


async def _relay_loop(
    local_mcp_url: str,
    relay_url: str,
    identity_path: Path | None = None,
    stop_event: threading.Event | None = None,
    on_status: Callable[[str, str, str], None] | None = None,
) -> None:
    try:
        import websockets  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError(
            "El modo --relay requiere el paquete `websockets` (instala con `pip install websockets`)."
        ) from exc

    identity = load_or_create_identity(identity_path)
    http_base, ws_url = normalize_relay_urls(relay_url)
    public_url = f"{http_base}/u/{identity['id']}/mcp"

    def emit(state: str, detail: str = "") -> None:
        if on_status:
            on_status(state, public_url, detail)
        else:
            msg = f"[RELAY] estado={state} url={public_url}"
            if detail:
                msg += f" detalle={detail}"
            print(msg, file=sys.stderr, flush=True)

    attempt = 0
    while not (stop_event and stop_event.is_set()):
        emit("conectando" if attempt == 0 else "reconectando")
        try:
            async with websockets.connect(
                ws_url,
                ping_interval=WS_PING_INTERVAL,
                ping_timeout=WS_PING_TIMEOUT,
                close_timeout=10,
                max_size=8 * 1024 * 1024,
            ) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "register",
                            "id": identity["id"],
                            "secret": identity["secret"],
                        }
                    )
                )

                ping_task: asyncio.Task[None] | None = None
                sem = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

                async def pinger() -> None:
                    while True:
                        await asyncio.sleep(PING_INTERVAL_SECONDS)
                        await ws.send(json.dumps({"type": "ping"}))

                async def handle_request(msg: dict[str, Any]) -> None:
                    async with sem:
                        result = await asyncio.to_thread(
                            _forward_local_http,
                            local_mcp_url,
                            str(msg.get("method") or "POST"),
                            dict(msg.get("headers") or {}),
                            msg.get("body"),
                        )
                        try:
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "http_response",
                                        "reqId": msg.get("reqId"),
                                        "status": result["status"],
                                        "headers": result["headers"],
                                        "body": result["body"],
                                    }
                                )
                            )
                        except Exception:
                            return

                try:
                    async for raw in ws:
                        if stop_event and stop_event.is_set():
                            break
                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        mtype = msg.get("type")
                        if mtype == "registered":
                            attempt = 0
                            emit("conectado")
                            if ping_task is None:
                                ping_task = asyncio.create_task(pinger())
                        elif mtype == "error":
                            emit("error", str(msg.get("message") or "Error del relay"))
                        elif mtype == "http_request":
                            asyncio.create_task(handle_request(msg))
                finally:
                    if ping_task is not None:
                        ping_task.cancel()
        except Exception as exc:
            if stop_event and stop_event.is_set():
                break
            attempt += 1
            wait_s = min(15, 2 ** min(attempt - 1, 4))
            emit("reconectando", f"{exc} (reintento en {wait_s}s)")
            await asyncio.sleep(wait_s)


def start_relay_background(
    local_mcp_url: str,
    relay_url: str = DEFAULT_RELAY_URL,
    identity_path: Path | None = None,
) -> tuple[str, threading.Event, threading.Thread]:
    """Arranca el cliente relay en un hilo daemon y devuelve `(public_url, stop_event, thread)`."""
    identity = load_or_create_identity(identity_path)
    http_base, _ = normalize_relay_urls(relay_url)
    public_url = f"{http_base}/u/{identity['id']}/mcp"
    stop_event = threading.Event()

    def _runner() -> None:
        asyncio.run(
            _relay_loop(
                local_mcp_url=local_mcp_url,
                relay_url=relay_url,
                identity_path=identity_path,
                stop_event=stop_event,
            )
        )

    thread = threading.Thread(target=_runner, name="iusgraph-relay", daemon=True)
    thread.start()
    return public_url, stop_event, thread
