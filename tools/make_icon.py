"""Regenerate icon.ico from the app's own drawing code.

    python tools/make_icon.py

Run with the app's environment (`.venv\\Scripts\\python.exe`) so PyQt6 is
available. The icon is committed, so this is only needed after a design change.
"""
import importlib.util
import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "icon.ico"


def main() -> int:
    app = QApplication(sys.argv)
    spec = importlib.util.spec_from_file_location("ska", ROOT / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ska"] = module          # dataclasses need the module registered
    spec.loader.exec_module(module)

    icon = module.make_app_icon()
    saved = icon.pixmap(256, 256).save(str(TARGET), "ICO")
    print(f"{'saved' if saved else 'failed'}: {TARGET}")
    return 0 if saved else 1


if __name__ == "__main__":
    sys.exit(main())
