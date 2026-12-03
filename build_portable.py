"""Build the public Windows x64 bundle."""

import argparse
from importlib import metadata
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from mapdesk_routes import local_map_image


ROOT = Path(__file__).resolve().parent
ASSET = "shiny-helper-windows-x64"


def dependency_licenses(dependency_dir=None):
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        yield python_license, Path("licenses/Python.txt")
    for name in ("numpy", "opencv-python-headless", "Pillow", "PyInstaller", "windows-capture"):
        try:
            package = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            if name != "windows-capture" or dependency_dir is None:
                raise
            package = next(metadata.distributions(name=name, path=[str(dependency_dir)]))
        for item in package.files or ():
            if any(key in item.name.lower() for key in ("licen", "copying", "notice")):
                source = package.locate_file(item)
                if source.is_file():
                    yield source, Path("licenses") / name / item.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependency-dir", type=Path, help="Optional directory containing windows_capture.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--routes-only", action="store_true", help="Build the standalone offline route viewer.")
    parser.add_argument("--player-maps", type=Path, help="Directory of calibrated PNG or WebP maps for display.")
    parser.add_argument("--tracking-maps", type=Path, help="Optional directory of maps for terrain matching.")
    parser.add_argument("--gitee-repo", help="Default Gitee repository URL for portable updates.")
    parser.add_argument("--release-bundle", action="store_true", help="Use the public EXE and ZIP filenames.")
    args = parser.parse_args()
    if sys.platform != "win32" or struct.calcsize("P") != 8 or sys.version_info[:2] != (3, 13):
        parser.error("Use Windows x64 and Python 3.13.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="shiny-public-", dir=output) as workspace:
        work = Path(workspace)
        bundle = work / "bundle"
        bundle.mkdir()
        shutil.copy2(ROOT / "README.md", bundle)
        shutil.copy2(ROOT / "THIRD_PARTY.md", bundle)
        for source, filename in dependency_licenses(args.dependency_dir):
            target = bundle / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        entry = ROOT / "mapdesk.py"
        if args.routes_only:
            entry = work / "offline_routes.py"
            entry.write_text('from mapdesk import main\n\nmain(["--routes-only"])\n', encoding="utf-8")
        command = [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
                   "--name", "Shiny helper", "--icon", str(ROOT / "assets" / "shiny-helper.ico"),
                   "--specpath", str(work), "--workpath", str(work / "build"), "--distpath", str(work / "out"),
                   "--paths", str(ROOT),
                   "--hidden-import", "windows_capture",
                   "--add-data", f"{ROOT / 'assets' / 'markers' / 'rare-reference.png'}:assets/markers",
                   "--add-data", f"{ROOT / 'assets' / 'rare-alert.wav'}:.",
                   "--add-data", f"{ROOT / 'assets' / 'shiny-helper.ico'}:assets",
                   "--add-data", f"{ROOT / 'assets' / 'scan-routes.json'}:assets",
                   "--add-data", f"{bundle / 'licenses'}:licenses",
                   "--add-data", f"{ROOT / 'THIRD_PARTY.md'}:licenses"]
        if args.dependency_dir:
            command += ["--paths", str(args.dependency_dir.resolve())]
        if args.player_maps:
            for region in ("xysg", "fls"):
                command += ["--add-data", f"{local_map_image(args.player_maps.resolve(), region)}:assets/player-maps"]
        if args.tracking_maps:
            for region in ("xysg", "fls"):
                command += ["--add-data", f"{local_map_image(args.tracking_maps.resolve(), region)}:assets/tracking-maps"]
        if args.gitee_repo:
            from update_manager import gitee_repository
            try:
                repository = gitee_repository(args.gitee_repo)
            except ValueError as error:
                parser.error(str(error))
            import json
            update_source = work / "update-source.json"
            update_source.write_text(json.dumps({"gitee": repository}), encoding="utf-8")
            command += ["--add-data", f"{update_source}:assets"]
        subprocess.run([*command, str(entry)], cwd=ROOT, check=True)
        executable = work / "out" / "Shiny helper.exe"
        if args.routes_only and not args.release_bundle:
            print(shutil.copy2(executable, output / "Shiny.helper-routes.exe"), flush=True)
            return
        shutil.copy2(executable, output / "Shiny.helper.exe")
        shutil.copy2(executable, bundle)
        print(shutil.make_archive(str(output / ASSET), "zip", root_dir=bundle), flush=True)


if __name__ == "__main__":
    main()
