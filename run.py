"""Path-stable entry for MCP clients."""
import os
from pathlib import Path
import runpy

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    runpy.run_module("brain", run_name="__main__")
