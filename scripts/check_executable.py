import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def check(command, version):
    with TemporaryDirectory() as work:
        url_file = Path(work) / "url.txt"
        process = subprocess.Popen([*command, "--no-browser", "--data-dir", work, "--url-file", url_file])
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(f"Application exited during startup with code {process.returncode}")
                url = url_file.read_text(encoding="ascii") if url_file.exists() else ""
                if re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{3,4}", url):
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("Application did not report a loopback URL")

            def get(path):
                with urllib.request.urlopen(url + path, timeout=5) as response:
                    return response.read().decode("utf-8")

            html = get("/")
            token = re.search(r'<meta name="session" content="([^"]+)">', html)
            if not (token and 'lang="ja"' in html and f'<span class="version">{version}</span>' in html):
                raise RuntimeError("Application assets or build version are incorrect")
            get("/style.css")
            get("/wizard.js")
            with urllib.request.urlopen(url + "/favicon.ico", timeout=5) as icon:
                if icon.headers.get_content_type() != "image/x-icon" or icon.read(4) != bytes([0, 0, 1, 0]):
                    raise RuntimeError("The application icon is missing or invalid")

            def post(path, payload):
                request = urllib.request.Request(
                    url + path, json.dumps(payload).encode(),
                    {"Origin": url, "X-Session": token[1], "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    return json.load(response)

            post("/config/source", {"source": "v7-sample"})
            post("/config/target", {"target": "phr-sample"})
            package = post("/export", {"first": "2026-01", "last": "2026-03"})
            payload = {"package": package, "target": "phr-sample", "months": ["2026-01", "2026-03"]}
            if post("/import", payload)["inserted"] != 8 or not post("/verify", payload)["matched"]:
                raise RuntimeError("Sample import or readback failed")
            post("/exit", {})
            if process.wait(timeout=10):
                raise RuntimeError("Application did not exit successfully")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--source"]:
        check([sys.executable, str(ROOT / "app.py")], (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip())
    else:
        [exe] = (ROOT / "dist").glob("*/V7-PHR-Meisai.exe")
        check([str(exe)], exe.parent.name)
    print("Sample startup, import, readback and shutdown passed")
