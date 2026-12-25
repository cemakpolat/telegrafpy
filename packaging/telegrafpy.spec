# One program that needs no Python: pip install pyinstaller && pyinstaller packaging/telegrafpy.spec
# The result is dist/telegrafpy, for the system and processor type it was built on. It contains
# the client libraries that are installed at build time.
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
sys.path.insert(0, str(root))

a = Analysis(
    [str(root / "agent.py")],
    pathex=[str(root)],
    # Plugins are found by looking at the files in plugins/, and imported by name
    datas=[(str(root / "plugins" / kind / "*.py"), f"plugins/{kind}")
           for kind in ("inputs", "outputs", "processors", "aggregators")]
    + [(str(root / "extensions/agentic/playbooks/*.yaml"), "extensions/agentic/playbooks")]
    + collect_data_files("kafka"),  # it reads its protocol from files
    hiddenimports=collect_submodules("kafka") + [name for package in ("plugins", "core", "extensions") for name in collect_submodules(package)],
)
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="telegrafpy", console=True)
