"""Generate the public board schema independently of PT credentials."""

from pathlib import Path
from types import SimpleNamespace
import json
import subprocess
import sys
import tempfile
from fastapi import FastAPI

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "server/src"))
from clusterx_monitor.dashboard import router

app = FastAPI()
app.include_router(router(SimpleNamespace(snapshots=None)))
with tempfile.TemporaryDirectory() as tmp:
    source = Path(tmp) / "openapi.json"
    source.write_text(json.dumps(app.openapi()))
    subprocess.run(
        [
            "npm",
            "exec",
            "--yes",
            "--package=openapi-typescript@7.10.1",
            "--",
            "openapi-typescript",
            str(source),
            "-o",
            str(root / "web/src/generated.ts"),
        ],
        cwd=tmp,
        check=True,
    )
