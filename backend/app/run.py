"""Entry point: python -m app.run"""
import os
import socket
import threading
import webbrowser

import uvicorn

from app import config


def main():
    with socket.socket() as s:
        if s.connect_ex((config.HOST, config.PORT)) == 0:
            print(f"Port {config.PORT} is already in use. Is the app already running? "
                  f"Open http://{config.HOST}:{config.PORT} or run stop.bat first.")
            raise SystemExit(1)
    config.PID_FILE.write_text(str(os.getpid()))
    url = f"http://{config.HOST}:{config.PORT}"
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Gmail Bulk Attachment Downloader running at {url}  (press Ctrl+C to stop)")
    try:
        uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_level="warning")
    finally:
        config.PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
