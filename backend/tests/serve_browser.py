"""Run an isolated migrated API for Playwright against a socket chosen by the OS."""
import os
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket

from alembic import command
from alembic.config import Config
from uvicorn import Config as UvicornConfig, Server


def main():
    command.upgrade(Config("alembic.ini"), "head")
    with socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))

        stop_file = Path(os.environ["STOCKWISE_STORAGE"]) / "stop-browser-api"

        class BrowserServer(Server):
            async def on_tick(self, counter):
                return stop_file.exists() or await super().on_tick(counter)

            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    print(f"STOCKWISE_TEST_API=http://127.0.0.1:{listener.getsockname()[1]}", flush=True)

        server = BrowserServer(UvicornConfig("stockwise.api:app", log_level="warning"))
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()



