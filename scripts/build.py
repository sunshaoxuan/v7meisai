import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def allocate(state_dir, base, run_number=None, attempt="1"):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]{3}", base):
        raise ValueError("VERSION must use 0.0.000 format")
    major, minor, patch = map(int, base.split("."))
    floor = minor * 1000 + patch
    if run_number:
        if not 1 <= int(attempt) <= 100:
            raise ValueError("Workflow attempts must be in the range 1–100")
        sequence = floor + int(run_number) * 100 + int(attempt) - 1
        return f"{major}.{sequence // 1000}.{sequence % 1000:03}"
    current = floor
    while True:
        current += 1
        try:
            (state_dir / f"allocated-{major}-{current}").touch(exist_ok=False)
            break
        except FileExistsError:
            continue
    return f"{major}.{current // 1000}.{current % 1000:03}"


def sign_executable(path, thumbprint):
    signtool = os.environ.get("MEISAI_SIGNTOOL", "signtool")
    timestamp = os.environ["MEISAI_TIMESTAMP_URL"]
    store = ["/sm"] if os.environ.get("MEISAI_SIGN_MACHINE_STORE") == "1" else []
    subprocess.run(
        [signtool, "sign", *store, "/sha1", thumbprint, "/fd", "SHA256",
         "/tr", timestamp, "/td", "SHA256", str(path)],
        check=True,
    )
    subprocess.run([signtool, "verify", "/pa", "/tw", str(path)], check=True)


def main():
    work = ROOT / ".build"
    work.mkdir(exist_ok=True)
    base = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
    version = allocate(work, base,
                       os.environ.get("GITHUB_RUN_NUMBER"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    thumbprint = os.environ.get("MEISAI_SIGN_THUMBPRINT", "").strip()
    if thumbprint and (not re.fullmatch(r"[0-9a-fA-F]{40}", thumbprint) or not os.environ.get("MEISAI_TIMESTAMP_URL")):
        raise ValueError("Signing requires a certificate thumbprint and a timestamp URL")
    stage = work / version
    stage.mkdir()
    try:
        for file in ("app.py", "payroll.py", "postgres_sync.py"):
            shutil.copy2(ROOT / file, stage)
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--console",
             "--name", "PayrollWorker", "app.py"],
            cwd=stage, check=True,
        )
        worker = stage / "dist" / "PayrollWorker.exe"
        if thumbprint:
            sign_executable(worker, thumbprint)
        dotnet = os.environ.get("MEISAI_DOTNET", "dotnet")
        subprocess.run(
            [dotnet, "publish", str(ROOT / "desktop" / "Meisai.csproj"), "-c", "Release",
             "-r", "win-x64", "--self-contained", "true", "-p:PublishSingleFile=true",
             "-p:IncludeNativeLibrariesForSelfExtract=true", "-p:EnableCompressionInSingleFile=true",
             f"-p:MeisaiVersion={version}", f"-p:WorkerPath={worker}", "-p:DebugType=None",
             "-o", str(stage / "publish")],
            cwd=ROOT, check=True,
        )
        if thumbprint:
            sign_executable(stage / "publish" / "V7-PHR-Meisai.exe", thumbprint)
        shutil.copy2(ROOT / "meisai.config.example.json", stage / "publish")
        shutil.copytree(stage / "publish", ROOT / "dist" / version)
    finally:
        shutil.rmtree(stage)
    print(f"Built version {version}")


if __name__ == "__main__":
    main()
