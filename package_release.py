"""Build the bridge against a local Steam installation and assemble the Windows release."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
ARCHIVE = "sts2-ai-spectator-v0.1.0-windows.zip"


def package(game, dotnet):
    game = game.resolve()
    if not (game / "data_sts2_windows_x86_64" / "sts2.dll").is_file():
        raise ValueError("Expected the Windows Steam directory containing SlayTheSpire2.exe")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as tmp:
        staging = Path(tmp)
        subprocess.run([dotnet, "build", str(ROOT/"mod"/"STS2_MCP.csproj"), "-c", "Release",
                        "--nologo", "-o", str(staging)], check=True,
                       env={**os.environ, "STS2GameDir": str(game)})
        files = {
            "mods/STS2_MCP/STS2_MCP.dll": staging / "STS2_MCP.dll",
            "mods/STS2_MCP/STS2_MCP.json": ROOT / "mod" / "mod_manifest.json",
            "mod/LICENSE": ROOT / "mod" / "LICENSE",
        }
        for name in ("spectate.py", "provider.py", "README.md", "THIRD_PARTY.md"):
            files[name] = ROOT / name
        archive = staging / ARCHIVE
        with ZipFile(archive, "w", ZIP_DEFLATED) as z:
            for member, source in files.items():
                z.write(source, member)
        archive.replace(dist / ARCHIVE)
    digest = hashlib.sha256((dist / ARCHIVE).read_bytes()).hexdigest()
    (dist / (ARCHIVE + ".sha256")).write_text(f"{digest}  {ARCHIVE}\n", encoding="ascii")
    print(dist / ARCHIVE)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", type=Path, help="Path to the local Slay the Spire 2 game directory")
    cli.add_argument("--dotnet", default="dotnet", help="Path to the .NET SDK executable")
    args = cli.parse_args()
    package(args.game, args.dotnet)
