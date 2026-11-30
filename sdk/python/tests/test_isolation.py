import subprocess
import sys
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
MODULES = [
    "veto_guard",
    "veto_guard.errors",
    "veto_guard.client",
    "veto_guard.guard",
    "veto_guard._json",
]

BLOCKER = """
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name == "veto" or name.startswith("veto."):
            raise ImportError("veto-guard imported the server package: " + name)
        return None
sys.meta_path.insert(0, Block())
sys.path.insert(0, {root!r})
import importlib
for name in {modules!r}:
    importlib.import_module(name)
print("ok")
"""


def test_sdk_imports_without_veto() -> None:
    code = BLOCKER.format(root=str(SDK_ROOT), modules=MODULES)
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"
