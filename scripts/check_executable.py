import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]

with TemporaryDirectory() as work:
    report = Path(work) / "result"
    environment = dict(os.environ, MEISAI_SMOKE_RESULT=str(report), MEISAI_TEST_DATA=work)
    if sys.argv[1:]:
        command = sys.argv[1:]
    else:
        [exe] = (ROOT / "dist").glob("*/V7-PHR-Meisai.exe")
        command = [str(exe)]
    subprocess.run(command, env=environment, cwd=ROOT, timeout=180, check=True)
    result = report.read_text(encoding="utf-8")
    if result != "ok":
        raise RuntimeError(result)
print("Native window, selected-month import and readback passed")
