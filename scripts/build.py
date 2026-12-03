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


def main():
    work = ROOT / ".build"
    work.mkdir(exist_ok=True)
    base = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
    version = allocate(work, base,
                       os.environ.get("GITHUB_RUN_NUMBER"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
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
        dotnet = os.environ.get("MEISAI_DOTNET", "dotnet")
        subprocess.run(
            [dotnet, "publish", str(ROOT / "desktop" / "Meisai.csproj"), "-c", "Release",
             "-r", "win-x64", "--self-contained", "true", "-p:PublishSingleFile=true",
             "-p:IncludeNativeLibrariesForSelfExtract=true", "-p:EnableCompressionInSingleFile=true",
             f"-p:MeisaiVersion={version}", f"-p:WorkerPath={stage / 'dist' / 'PayrollWorker.exe'}",
             "-o", str(ROOT / "dist" / version)],
            cwd=ROOT, check=True,
        )
    finally:
        shutil.rmtree(stage)
    print(f"Built version {version}")


if __name__ == "__main__":
    main()
