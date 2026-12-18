"""Minimal HTTP server exposing /health, /ready, and /metrics for worker processes."""

from __future__ import annotations

import asyncio
import logging
import os

from backend.app.core.metrics import metrics_bytes

logger = logging.getLogger(__name__)


async def start_worker_health_server(port: int) -> asyncio.Server | None:
    if port <= 0:
        return None
    host = os.environ.get("SMMS_WORKER_HEALTH_HOST", "127.0.0.1")

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            parts = line.decode("ascii", errors="replace").split()
            path = parts[1] if len(parts) >= 2 else "/"
            if path == "/metrics":
                body, ctype = metrics_bytes()
                status = "200 OK"
            elif path in ("/health", "/ready"):
                body = b'{"status":"ok"}\n'
                ctype = "application/json"
                status = "200 OK"
            else:
                body = b'{"status":"not found"}\n'
                ctype = "application/json"
                status = "404 Not Found"
            header = (
                f"HTTP/1.1 {status}\r\n"
                f"Content-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(header + body)
            await writer.drain()
        except Exception:
            logger.debug("worker health request error", exc_info=True)
        finally:
            writer.close()

    server = await asyncio.start_server(handle, host, port)
    logger.info("worker health/metrics listening on %s:%d", host, port)
    return server
