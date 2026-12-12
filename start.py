"""Start Shuffle Sync and open it in the browser."""

import os
import socket
import threading
import time
import webbrowser

import uvicorn

HOST = "127.0.0.1"


def pick_port(start: int = 8765, tries: int = 25) -> int:
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, port))
                return port
            except OSError:
                continue
    raise SystemExit("No free port available on 127.0.0.1")


def main() -> None:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    port = pick_port()
    url = f"http://{HOST}:{port}/"

    def open_browser() -> None:
        # wait for the server socket to actually accept connections
        for _ in range(200):
            try:
                with socket.create_connection((HOST, port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.1)
        time.sleep(0.15)
        webbrowser.open(url)

    threading.Thread(target=open_browser, daemon=True).start()

    print()
    print("  Shuffle Sync is running at  " + url)
    print("  Leave this window open while you use the app.")
    print("  Press Ctrl+C to stop.")
    print()

    uvicorn.run("app:app", host=HOST, port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
