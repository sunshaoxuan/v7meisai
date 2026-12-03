import argparse
import hmac
import json
import os
import secrets
import sqlite3
import sys
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import payroll

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "web"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()


class Application(HTTPServer):
    def __init__(self, path):
        super().__init__(("127.0.0.1", 0), Handler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.authority}"
        self.token = secrets.token_urlsafe()
        self.target = path
        self.source_configured = False
        self.target_configured = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def json(self, status, payload):
        self.send(status, payroll.canonical(payload), "application/json; charset=utf-8")

    def do_GET(self):
        if self.headers.get("Host") != self.server.authority:
            self.json(403, {"error": "接続先を確認してください。"})
            return
        if self.path == "/favicon.ico":
            self.send(204, b"", "image/x-icon")
            return
        files = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
                 "/wizard.js": ("wizard.js", "text/javascript")}
        if self.path not in files:
            self.json(404, {"error": "ページが見つかりません。"})
            return
        name, content_type = files[self.path]
        content = (ASSETS / name).read_text(encoding="utf-8-sig")
        if self.path == "/":
            content = content.replace("__TOKEN__", self.server.token).replace("__VERSION__", VERSION)
        self.send(200, content.encode("utf-8"), content_type + "; charset=utf-8")

    def do_POST(self):
        app = self.server
        token = self.headers.get("X-Session", "")
        if (
            self.headers.get("Host") != app.authority
            or self.headers.get("Origin") != app.url
            or not token.isascii() or not hmac.compare_digest(token, app.token)
        ):
            self.json(403, {"error": "起動時に開いた画面から操作してください。"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= payroll.MAX_PACKAGE + 4096:
                raise payroll.PayrollError("読み込めるファイルのサイズを超えています。")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise payroll.PayrollError("入力内容を確認してください。")
            result = self.execute(data)
        except payroll.PayrollError as error:
            self.json(400, {"error": str(error)})
        except (ValueError, UnicodeError, RecursionError):
            self.json(400, {"error": "入力内容を確認してください。"})
        except (OSError, sqlite3.Error):
            self.json(500, {"error": "取込先のフォルダーとアクセス権を確認してください。"})
        else:
            self.json(200, result)

    def execute(self, data):
        app = self.server
        if self.path == "/config/source":
            app.source_configured = data.get("source") == payroll.SOURCE
            return {"ready": app.source_configured}
        if self.path == "/config/target":
            app.target_configured = False
            if data.get("target") == payroll.TARGET:
                app.target.parent.mkdir(parents=True, exist_ok=True)
                with closing(payroll.open_target(app.target)):
                    app.target_configured = True
            return {"ready": app.target_configured}
        if self.path == "/export":
            if not app.source_configured:
                raise payroll.PayrollError("V7 の設定を確認してください。")
            return payroll.make_package(data.get("first"), data.get("last"))
        package = data.get("package")
        if self.path == "/inspect":
            return {"months": payroll.summarize(payroll.inspect_package(package))}
        if self.path in ("/import", "/verify"):
            if not app.target_configured or data.get("target") != payroll.TARGET:
                raise payroll.PayrollError("PHR の取込先設定を確認してください。")
            action = payroll.import_package if self.path == "/import" else payroll.verify_target
            return action(app.target, package, data.get("months"))
        if self.path == "/exit":
            import threading
            threading.Thread(target=app.shutdown, daemon=True).start()
            return {}
        raise payroll.PayrollError("操作を確認してください。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--url-file", type=Path)
    args = parser.parse_args()
    if args.url_file and not args.no_browser:
        parser.error("--url-file requires --no-browser")
    default_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "V7-PHR-Meisai"
    with Application((args.data_dir or default_dir) / "sample.sqlite3") as app:
        if args.no_browser:
            if args.url_file:
                args.url_file.write_text(app.url, encoding="ascii")
            elif sys.stdout is not None:
                print(app.url, flush=True)
        else:
            webbrowser.open(app.url)
        app.serve_forever()


if __name__ == "__main__":
    main()
