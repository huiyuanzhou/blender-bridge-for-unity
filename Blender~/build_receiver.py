"""Build the installable Blender add-on ZIP from the same importer shipped to Unity."""
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED


if __name__ == "__main__":
    source = Path(__file__).resolve().parent
    editor = source.parent / "Editor"
    with ZipFile(sys.argv[1], "w", ZIP_DEFLATED) as archive:
        for path in (
            source / "append_receiver" / "__init__.py",
            editor / "blender-bridge-injector.py",
            editor / "blender_bridge_materials.py",
            editor / "blender_bridge_tints.py",
        ):
            archive.write(path, f"blender_bridge_append_receiver/{path.name}")
