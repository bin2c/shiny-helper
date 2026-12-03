"""Prepare the pinned APBetterMap dependency locally on first launch."""

from hashlib import sha256
import errno
import msvcrt
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

from mapdesk_live import use_map_modules
from mapdesk_routes import REGIONS


MAP_VERSION = "v1.7.0"
MAP_EXECUTABLE = "APbetterMap.exe"
ARCHIVE_NAME = f"APbetterMap-{MAP_VERSION}-win64-full.zip"
ARCHIVE_URL = f"https://github.com/KaCarl19/APbetterMap/releases/download/{MAP_VERSION}/{ARCHIVE_NAME}"
ARCHIVE_BYTES = 124467149
ARCHIVE_SHA256 = "a218e4cdcc2f54ecc18d0a25040de69762d31879f4bb3e502432e6de42371228"
CHUNK_BYTES = 1 << 20
CACHE_SUFFIXES = (".json", "_z7_d2.png", "_z7_d2_mask.png", "_z7_d8.png", "_z7_d8_mask.png")
SOURCE_NOTICE = "素材来源与免责声明.txt"


class SetupCancelled(Exception):
    pass


def cached_regions(executable):
    if not executable.is_file():
        return set()
    cache = executable.parent / "maps" / "cache"
    return {region for region in REGIONS if all((cache / f"{region}{suffix}").is_file()
                                                for suffix in CACHE_SUFFIXES)}


def download_archive(target, report):
    report("正在连接 APBetterMap 官方下载源…")
    request = Request(ARCHIVE_URL, headers={"User-Agent": "Shiny-helper"})
    with urlopen(request, timeout=20) as response, target.open("wb") as output:
        total = 0
        while block := response.read(CHUNK_BYTES):
            total += len(block)
            if total > ARCHIVE_BYTES:
                raise ValueError("地图依赖大小与官方版本不符。")
            output.write(block)
            report(f"正在下载地图 {total / 1e6:.1f} / {ARCHIVE_BYTES / 1e6:.1f} MB", total / ARCHIVE_BYTES)


def unpack_maps(archive_path, target, report):
    report("正在验证官方地图包…")
    digest, total = sha256(), 0
    with archive_path.open("rb") as archive:
        while block := archive.read(CHUNK_BYTES):
            total += len(block)
            if total > ARCHIVE_BYTES:
                raise ValueError("地图依赖大小与官方版本不符。")
            digest.update(block)
            report("正在验证官方地图包…", total / ARCHIVE_BYTES)
        if total != ARCHIVE_BYTES or digest.hexdigest() != ARCHIVE_SHA256:
            raise ValueError("地图包校验失败。请重新下载 APBetterMap v1.7.0 完整版。")
        report("正在解压地图资源…")
        with ZipFile(archive) as package:
            programs = [PurePosixPath(item.filename) for item in package.infolist()
                        if not item.is_dir() and PurePosixPath(item.filename).name == MAP_EXECUTABLE]
            if len(programs) != 1:
                raise ValueError("官方地图包中找不到唯一的 APbetterMap.exe。")
            prefix = programs[0].parent
            for item in package.infolist():
                path = PurePosixPath(item.filename)
                if item.is_dir() or path.is_absolute() or ".." in path.parts or "\\" in item.filename:
                    continue
                if not path.is_relative_to(prefix):
                    continue
                relative = path.relative_to(prefix)
                is_map = len(relative.parts) > 2 and relative.parts[:2] in (
                    ("maps", "native"), ("maps", "poi"), ("maps", "tiles"))
                if not is_map and relative not in (PurePosixPath(MAP_EXECUTABLE), PurePosixPath(SOURCE_NOTICE)):
                    continue
                report("正在解压地图资源…")
                dest = target.joinpath(*relative.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with package.open(item) as content, dest.open("wb") as output:
                    copyfileobj(content, output)
    if not (target / MAP_EXECUTABLE).is_file() or not (target / "maps" / "tiles").is_dir():
        raise ValueError("地图包缺少定位模块或底图瓦片。")


def prepare_caches(executable, report):
    missing = set(REGIONS) - cached_regions(executable)
    if not missing:
        return executable
    report("正在生成地图缓存，首次启动请稍候…")
    use_map_modules(executable)
    from bsm.mapdata import build_maps

    build_maps(root=executable.parent / "maps", regions=[region for region in REGIONS if region in missing],
               status=report)
    if cached_regions(executable) != set(REGIONS):
        raise ValueError("地图缓存未完成。请检查 APBetterMap 地图资源是否完整。")
    return executable


def prepare_dependency(directory, app_dir, selected, update, cancelled):
    last = None

    def report(message, fraction=None):
        nonlocal last
        if cancelled.is_set():
            raise SetupCancelled
        state = message, fraction
        if state != last:
            update(*state)
            last = state

    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "map-setup.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                report("另一个助手窗口正在准备地图…")
                cancelled.wait(.2)
            else:
                break
        try:
            if selected is not None:
                return prepare_caches(selected, report)
            return install_official_maps(directory, app_dir, report)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def install_official_maps(directory, app_dir, report):
    parent = directory / "dependencies"
    parent.mkdir(parents=True, exist_ok=True)
    installed = parent / f"APbetterMap-{MAP_VERSION}"
    executable = installed / MAP_EXECUTABLE
    if executable.is_file():
        return prepare_caches(executable, report)

    with TemporaryDirectory(prefix="ap-map-", dir=parent) as workspace:
        workspace = Path(workspace)
        archive = app_dir / ARCHIVE_NAME
        if not archive.is_file():
            archive = workspace / ARCHIVE_NAME
            download_archive(archive, report)
        extracted = workspace / "maps-package"
        unpack_maps(archive, extracted, report)
        report("正在准备本地地图缓存…")
        extracted.rename(installed)
    return prepare_caches(executable, report)
