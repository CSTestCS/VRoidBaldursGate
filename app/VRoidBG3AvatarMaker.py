"""Entry point of the VRoid Avatar Maker for Baldur's Gate 3 (built into a .exe with PyInstaller)."""
import sys

from vroid_bg3.gui import main

if __name__ == "__main__":
    sys.exit(main())
