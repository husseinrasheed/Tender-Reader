"""Pack the connector for Claude Desktop: dist/tender-reader.mcpb"""

import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
FILES = ("manifest.json", "server.py", "pyproject.toml", "uv.lock")

target = ROOT / "dist" / "tender-reader.mcpb"
target.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
    for name in FILES:
        bundle.write(ROOT / "connector" / name, name)
print(target)
