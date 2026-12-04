"""Build the pinned Windows headless host from the user's own Steam copy."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".runtime"
HOST = CACHE / "sts2-cli"
REVISION = "fec723a21741a1a33a4f54dc9b28c50df31d6e45"
PROJECT = HOST / "src/Sts2Headless/Sts2Headless.csproj"
DLL = PROJECT.parent / "bin/Release/net9.0/Sts2Headless.dll"


def dotnet():
    local = CACHE / "dotnet/dotnet.exe"
    path = str(local) if local.exists() else shutil.which("dotnet")
    if not path:
        raise RuntimeError("Install the .NET 9 SDK before building the host")
    return path


def prepare(game):
    game = game.resolve()
    data = game / "data_sts2_windows_x86_64"
    if not (data / "sts2.dll").is_file():
        raise ValueError("Expected the Windows Slay the Spire 2 installation directory")
    CACHE.mkdir(exist_ok=True)
    if not HOST.exists():
        subprocess.run(["git", "init", "-q", str(HOST)], check=True)
        subprocess.run(["git", "fetch", "--depth=1",
                        "https://github.com/wuhao21/sts2-cli.git", REVISION], cwd=HOST, check=True)
        subprocess.run(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=HOST, check=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HOST, text=True).strip()
    if revision != REVISION:
        raise RuntimeError("Unexpected host version in " + str(HOST))
    lib = HOST / "lib"
    lib.mkdir(exist_ok=True)
    setup = (HOST / "setup.sh").read_text(encoding="utf8")
    names = setup.split("DLLS=(", 1)[1].split(")", 1)[0].split()
    for quoted in names:
        name = quoted.strip('"')
        shutil.copy2(data / name, lib / name)
    subprocess.run([sys.executable, str(HOST / "scripts/extract_localization.py"),
                    str(game / "SlayTheSpire2.pck")], check=True)
    # Reuse the two source files from the pinned upstream build recipe on Windows.
    patcher = CACHE / "patcher"
    patcher.mkdir(exist_ok=True)
    for name, delimiter in [("Patcher.csproj", "PROJ"), ("Program.cs", "CSHARP")]:
        source = setup.split("<< '" + delimiter + "'\n", 1)[1].split("\n" + delimiter, 1)[0]
        (patcher / name).write_text(source, encoding="utf8")
    subprocess.run([dotnet(), "run", "--project", str(patcher / "Patcher.csproj"),
                    "--", str(lib / "sts2.dll")], cwd=HOST, check=True)
    subprocess.run([dotnet(), "build", str(PROJECT), "-c", "Release", "--nologo"],
                   cwd=HOST, check=True)
    metadata = json.loads((game / "release_info.json").read_text(encoding="utf8"))
    metadata.update(host=revision, assembly_sha256=hashlib.sha256((data / "sts2.dll").read_bytes()).hexdigest())
    (CACHE / "build.json").write_text(json.dumps(metadata, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path)
    prepare(parser.parse_args().game)
