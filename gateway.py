"""Lookify Unified-Origin Reverse Proxy Gateway.

Serves both the Flask Storefront/API (internal port 8001) and the Streamlit AI Studio
(internal port 8501, mounted at /studio) behind a single origin (default 0.0.0.0:8000)
so laptops, tablets, Android phones, and iPhones can use all features without
cross-port or localhost issues.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from urllib.parse import urlencode

import httpx
import uvicorn
import websockets
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

GATEWAY_HOST = os.getenv("GATEWAY_HOST", "0.0.0.0").strip() or "0.0.0.0"
GATEWAY_PORT = int(os.getenv("GATEWAY_PORT", "8000"))
FLASK_INTERNAL_URL = os.getenv("LOOKIFY_FLASK_INTERNAL_URL", "http://127.0.0.1:8001").rstrip("/")
STREAMLIT_INTERNAL_URL = os.getenv("LOOKIFY_STREAMLIT_INTERNAL_URL", "http://127.0.0.1:8501").rstrip("/")
STUDIO_PREFIX = "/" + (os.getenv("LOOKIFY_STUDIO_URL", "/studio").strip("/") or "studio")

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "content-encoding",
}

WS_SKIP_HEADERS = {
    "host",
    "connection",
    "upgrade",
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-extensions",
    "sec-websocket-protocol",
    "origin",
}


def _to_ws_url(http_url: str) -> str:
    if http_url.startswith("https://"):
        return "wss://" + http_url[len("https://"):]
    if http_url.startswith("http://"):
        return "ws://" + http_url[len("http://"):]
    return http_url


STREAMLIT_WS_URL = _to_ws_url(STREAMLIT_INTERNAL_URL)


def _build_forward_headers(request: Request) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = []
    client_ip = request.client.host if request.client else ""
    existing_xff = ""
    host_header = request.headers.get("host", "")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"

    for k, v in request.headers.items():
        kl = k.lower()
        if kl in HOP_BY_HOP_HEADERS:
            continue
        if kl == "x-forwarded-for":
            existing_xff = v
            continue
        headers.append((k, v))

    if client_ip:
        xff = f"{existing_xff}, {client_ip}" if existing_xff else client_ip
        headers.append(("x-forwarded-for", xff))
    if host_header:
        headers.append(("x-forwarded-host", host_header))
    headers.append(("x-forwarded-proto", proto))
    return headers


async def _proxy_http(request: Request, target_base: str, target_path: str) -> Response:
    client: httpx.AsyncClient = request.app.state.http_client
    query = request.url.query
    url = f"{target_base}{target_path}"
    if query:
        url = f"{url}?{query}"

    body = await request.body()
    req_headers = _build_forward_headers(request)

    try:
        upstream = await client.request(
            method=request.method,
            url=url,
            headers=req_headers,
            content=body if body else None,
        )
    except httpx.RequestError as exc:
        return Response(
            content=f"Upstream Lookify service unavailable ({target_base}): {exc}",
            status_code=502,
            media_type="text/plain; charset=utf-8",
        )

    out_headers: list[tuple[str, str]] = []
    for k, v in upstream.headers.multi_items():
        kl = k.lower()
        if kl in HOP_BY_HOP_HEADERS:
            continue
        out_headers.append((k, v))

    resp = Response(content=upstream.content, status_code=upstream.status_code)
    for k, v in out_headers:
        resp.headers.append(k, v)
    return resp


async def proxy_flask_http(request: Request) -> Response:
    path = request.url.path or "/"
    return await _proxy_http(request, FLASK_INTERNAL_URL, path)


async def redirect_studio_root(request: Request) -> Response:
    target = f"{STUDIO_PREFIX}/"
    if request.url.query:
        target = f"{target}?{request.url.query}"
    return RedirectResponse(url=target, status_code=307)


async def proxy_studio_http(request: Request) -> Response:
    path = request.url.path or f"{STUDIO_PREFIX}/"
    return await _proxy_http(request, STREAMLIT_INTERNAL_URL, path)


async def proxy_studio_ws(websocket: WebSocket) -> None:
    subprotocols_raw = websocket.headers.get("sec-websocket-protocol", "")
    requested_subprotocols = [s.strip() for s in subprotocols_raw.split(",") if s.strip()]
    accepted_subprotocol = requested_subprotocols[0] if requested_subprotocols else None

    await websocket.accept(subprotocol=accepted_subprotocol)

    path = websocket.url.path
    query = websocket.url.query
    target_ws = f"{STREAMLIT_WS_URL}{path}"
    if query:
        target_ws = f"{target_ws}?{query}"

    extra_headers: list[tuple[str, str]] = []
    for k, v in websocket.headers.items():
        if k.lower() in WS_SKIP_HEADERS:
            continue
        extra_headers.append((k, v))

    origin = websocket.headers.get("origin")

    try:
        async with websockets.connect(
            target_ws,
            origin=origin,
            subprotocols=requested_subprotocols or None,
            additional_headers=extra_headers,
            proxy=None,
            max_size=None,
            open_timeout=15,
            ping_interval=20,
            ping_timeout=20,
        ) as upstream_ws:

            async def client_to_upstream() -> None:
                try:
                    while True:
                        msg = await websocket.receive()
                        msg_type = msg.get("type")
                        if msg_type == "websocket.disconnect":
                            break
                        if msg.get("text") is not None:
                            await upstream_ws.send(msg["text"])
                        elif msg.get("bytes") is not None:
                            await upstream_ws.send(msg["bytes"])
                except WebSocketDisconnect:
                    pass

            async def upstream_to_client() -> None:
                try:
                    async for message in upstream_ws:
                        if isinstance(message, bytes):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)
                except websockets.ConnectionClosed:
                    pass

            t1 = asyncio.create_task(client_to_upstream())
            t2 = asyncio.create_task(upstream_to_client())
            done, pending = await asyncio.wait(
                [t1, t2], return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            for task in done:
                with contextlib.suppress(Exception):
                    task.result()
    except Exception:
        pass
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()


@contextlib.asynccontextmanager
async def lifespan(app_instance: Starlette):
    async with httpx.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(120.0, connect=10.0),
    ) as client:
        app_instance.state.http_client = client
        yield


ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]

routes = [
    WebSocketRoute(f"{STUDIO_PREFIX}/{{path:path}}", proxy_studio_ws),
    Route(STUDIO_PREFIX, redirect_studio_root, methods=ALL_METHODS),
    Route(f"{STUDIO_PREFIX}/", proxy_studio_http, methods=ALL_METHODS),
    Route(f"{STUDIO_PREFIX}/{{path:path}}", proxy_studio_http, methods=ALL_METHODS),
    Route("/", proxy_flask_http, methods=ALL_METHODS),
    Route("/{path:path}", proxy_flask_http, methods=ALL_METHODS),
]

app = Starlette(routes=routes, lifespan=lifespan)


if __name__ == "__main__":
    print(f"Starting Lookify Unified Gateway on http://{GATEWAY_HOST}:{GATEWAY_PORT}")
    print(f"  -> Flask upstream    : {FLASK_INTERNAL_URL}")
    print(f"  -> Streamlit upstream: {STREAMLIT_INTERNAL_URL}{STUDIO_PREFIX}")
    uvicorn.run(app, host=GATEWAY_HOST, port=GATEWAY_PORT, log_level="info", ws="auto")
