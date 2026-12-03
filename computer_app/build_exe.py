import ast
import os
import subprocess
import sys
import tempfile

'''
Builds computer_app/dist/ActivityTracker/ActivityTracker.exe (a PyInstaller one-folder build of
exe_entry.py), then runs its self-test. See exe_entry.py for why it's a thin launcher: the exe carries
Python + libraries, the program runs from the repo's .py files, so code changes never need a rebuild.

    python computer_app/build_exe.py        (needs: pip install pyinstaller)

End ActivityTracker.exe in Task Manager first (a running exe can't be overwritten). After building, rerun install_startup.ps1 so
the shortcuts (or the lockdown task) point at the exe instead of pythonw.exe.

Every library / standard-library module the repo's code imports is found by scanning the source, and
forced into the build -- PyInstaller can't see them itself because the exe never imports the code
directly. So: added a new import? Rebuild. The self-test at the end says if anything's missing.
'''

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(BASE_DIR)
SOURCE_DIRS = ("monitoring_system", "gui", "computer_app")
SKIP_FILES = {"dashboard.py"}  # the paused Pi dashboard (pywebview), not part of the app
# imported in ways the scan can't see (inside functions of libraries, plugins)
EXTRA_IMPORTS = ["PIL.IcoImagePlugin", "PIL.ImageDraw", "pystray._win32", "tkinter.ttk", "tkinter.font",
                 "tkinter.messagebox", "tkinter.simpledialog", "tkinter.filedialog", "numpy"]
# packages whose submodules / data files load lazily (the Claude SDK, HEIC support)
COLLECT_ALL = ["anthropic", "pillow_heif", "certifi"]
DIST_DIR = os.path.join(BASE_DIR, "dist")
EXE_PATH = os.path.join(DIST_DIR, "ActivityTracker", "ActivityTracker.exe")
ICON_PATH = os.path.join(BASE_DIR, "icon.ico")

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=(1, 6, 0, 0), prodvers=(1, 6, 0, 0), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Activity Tracker'),
      StringStruct('FileDescription', 'Activity Tracker'),
      StringStruct('FileVersion', '1.6'),
      StringStruct('InternalName', 'ActivityTracker'),
      StringStruct('OriginalFilename', 'ActivityTracker.exe'),
      StringStruct('ProductName', 'Activity Tracker'),
      StringStruct('ProductVersion', '1.6')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def source_files():
    files = [os.path.join(REPO_DIR, name) for name in os.listdir(REPO_DIR) if name.endswith(".py")]
    for folder in SOURCE_DIRS:
        for root, dirs, names in os.walk(os.path.join(REPO_DIR, folder)):
            dirs[:] = [d for d in dirs if d not in ("dist", "build", "__pycache__", "extension")]
            files += [os.path.join(root, n) for n in names if n.endswith(".py") and n not in SKIP_FILES]
    return files


def imported_modules(files):
    """Every non-local module the source imports (absolute imports only, which is all this repo uses)."""
    local = {os.path.splitext(os.path.basename(f))[0] for f in files}
    found = set()
    for path in files:
        with open(path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module)
    return sorted(m for m in found if m.split(".")[0] not in local and m != "webview")


def main():
    if not os.path.exists(ICON_PATH):
        subprocess.run([sys.executable, os.path.join(BASE_DIR, "launcher.py"), "--write-icon", ICON_PATH], check=True)
    modules = sorted(set(imported_modules(source_files())) | set(EXTRA_IMPORTS))
    with tempfile.TemporaryDirectory() as work:
        version_file = os.path.join(work, "version.txt")
        with open(version_file, "w", encoding="utf-8") as f:
            f.write(VERSION_INFO)
        command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
                   "--name", "ActivityTracker", "--icon", ICON_PATH, "--version-file", version_file,
                   "--distpath", DIST_DIR, "--workpath", os.path.join(work, "build"), "--specpath", work,
                   "--log-level", "WARN"]
        for module in modules:
            command += ["--hidden-import", module]
        for package in COLLECT_ALL:
            command += ["--collect-all", package]
        command.append(os.path.join(BASE_DIR, "exe_entry.py"))
        print(f"building with {len(modules)} forced imports...")
        subprocess.run(command, check=True)

        result_path = os.path.join(work, "selftest.txt")
        subprocess.run([EXE_PATH, "--selftest", result_path], check=False, timeout=120)
        try:
            with open(result_path, "r", encoding="utf-8") as f:
                result = f.read()
        except OSError:
            result = "the self-test didn't write a result"
    if result != "ok":
        print(f"BUILT, BUT THE SELF-TEST FAILED:\n{result}")
        sys.exit(1)
    print(f"built and self-tested: {EXE_PATH}")
    print("Now rerun computer_app/install_startup.ps1 so the shortcuts use it.")


if __name__ == "__main__":
    main()
