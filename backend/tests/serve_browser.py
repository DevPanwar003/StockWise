"""Serve the test app on its own loopback socket until its parent's stdin pipe closes."""
import sys
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket
from threading import Thread

from uvicorn import Config, Server

from .isolation import create_app, migrate_test_database


def listen(port: int = 0):
    listener = socket(AF_INET, SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", port))
    except OSError:
        listener.close()
        raise
    return listener


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Pass a fresh isolated test workspace.")
    with listen() as listener:
        settings = migrate_test_database(Path(sys.argv[1]))

        class BrowserServer(Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    print(f"STOCKWISE_TEST_API=http://127.0.0.1:{listener.getsockname()[1]}", flush=True)

        server = BrowserServer(Config(create_app(settings), log_level="warning", proxy_headers=False))

        def stop_on_parent_exit():
            sys.stdin.buffer.read()
            server.should_exit = True

        Thread(target=stop_on_parent_exit, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
