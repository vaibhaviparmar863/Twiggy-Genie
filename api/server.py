"""Entrypoint for the Twiggy Commerce + MCP + Genie server.

Usage:
    python3 -m api.server [--host 127.0.0.1] [--port 8000] [--db db/twiggy.db]
"""

from __future__ import annotations

import argparse
import os
from http.server import ThreadingHTTPServer

from api.routes import make_handler
from api.service import TwiggyService
from db.store import DEFAULT_DB_PATH, Database
from mcp.server import TwiggyMCPServer


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str = DEFAULT_DB_PATH,
    simulator_interval: float = 0.0,
) -> tuple[ThreadingHTTPServer, TwiggyService, TwiggyMCPServer]:
    db = Database(db_path=db_path)
    service = TwiggyService(db)
    mcp_server = TwiggyMCPServer(service)

    server_holder: dict[str, ThreadingHTTPServer] = {}

    def server_url() -> str:
        srv = server_holder.get("srv")
        if srv is None:
            return f"http://{host}:{port}"
        actual_host, actual_port = srv.server_address[:2]
        if actual_host == "0.0.0.0":
            actual_host = "127.0.0.1"
        return f"http://{actual_host}:{actual_port}"

    handler_cls = make_handler(service, mcp_server, server_url)
    httpd = ThreadingHTTPServer((host, port), handler_cls)
    httpd.daemon_threads = True
    server_holder["srv"] = httpd

    if simulator_interval > 0:
        service.start_simulator(simulator_interval)

    return httpd, service, mcp_server


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Twiggy Commerce API + MCP + Genie server")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    ap.add_argument("--db", default=os.environ.get("TWIGGY_DB_PATH", DEFAULT_DB_PATH))
    ap.add_argument(
        "--simulator-interval",
        type=float,
        default=float(os.environ.get("SIMULATOR_INTERVAL_SECONDS", "20")),
        help="Seconds between automatic order status advances (0 disables background simulator)",
    )
    args = ap.parse_args()

    httpd, service, _ = create_server(
        host=args.host,
        port=args.port,
        db_path=args.db,
        simulator_interval=args.simulator_interval,
    )
    host, port = httpd.server_address[:2]
    print(f"Twiggy + Genie server listening on http://{host}:{port}")
    print(f"  - Web UI:          http://{host}:{port}/")
    print(f"  - MCP endpoint:    http://{host}:{port}/mcp")
    print(f"  - Eval token API:  POST http://{host}:{port}/api/eval/token")
    print(f"  - Health check:    http://{host}:{port}/api/health")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        service.stop_simulator()
        httpd.server_close()


if __name__ == "__main__":
    main()
