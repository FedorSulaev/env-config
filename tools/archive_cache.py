"""Local compressed archives only. The lock, never this cache, authorizes imports."""
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from m1_common import require, store_location


MAX_FILES = 32
MAX_BYTES = 1024**3
MAX_ARCHIVE = 256 * 1024**2


def validate(name, *scratch):
    path = Path(name)
    require(re.fullmatch(r'(/[A-Za-z0-9_.-]+)+', name) and str(path) == name and
            '..' not in path.parts and path.parts[1] not in ('nix', 'dev', 'proc', 'sys') and
            all(not path.is_relative_to(p) and not p.is_relative_to(path)
                for p in (*scratch, Path.cwd())), 'need separate absolute cache directory')
    store_location(path)


@contextmanager
def session(name):
    if name is None:
        yield None
        return
    with ExitStack() as stack:
        fd = None
        for part in Path(name).parts:
            fd = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            stack.callback(os.close, fd)
        info = os.fstat(fd)
        require(info.st_uid == os.getuid() and info.st_mode & 0o777 == 0o700, 'need private cache')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd


def inventory(fd):
    entries = {}
    size = 0
    with os.scandir(fd) as files:
        for item in files:
            key, _, digest = item.name.partition('.')
            info = item.stat(follow_symlinks=False)
            require(re.fullmatch('[a-f0-9]{64}\\.[a-f0-9]{64}', item.name) and key not in entries and
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid() and
                    stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= MAX_ARCHIVE,
                    'unsafe or incomplete cache entry')
            entries[key] = (item.name, digest, info)
            size += info.st_size
            require(len(entries) <= MAX_FILES and size <= MAX_BYTES, 'cache over capacity')
    return entries, size


def copy(src, dest, size):
    digest = hashlib.sha256()
    while block := src.read(1024**2):
        size -= len(block)
        require(size >= 0 and dest.write(block) == len(block), 'bad archive copy')
        digest.update(block)
    require(not size, 'short archive copy')
    dest.flush()
    return digest.hexdigest()


@contextmanager
def acquire(fd, node, archive, download):
    if fd is None:
        download(node, archive)
        yield
        return
    pin = [node[k] for k in ('repo', 'rev', 'narHash', 'path')]
    key = hashlib.sha256(json.dumps(pin).encode()).hexdigest()
    # A rewound directory stream can miss the newest entry on Btrfs.
    scan = os.open('.', os.O_DIRECTORY, dir_fd=fd)
    try:
        entries, size = inventory(scan)
    finally:
        os.close(scan)
    if key in entries:
        name, digest, info = entries[key]
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as src:
            require(os.path.samestat(info, os.fstat(src.fileno())) and
                    copy(src, archive, info.st_size) == digest, 'cache digest mismatch')
        yield
        return

    require(len(entries) < MAX_FILES and size < MAX_BYTES, 'cache at capacity')
    download(node, archive)
    length = archive.tell()
    require(size + length <= MAX_BYTES, 'insufficient cache capacity')
    yield  # Publish only after Nix validates this pin and returns the exact expected path.
    archive.seek(0)
    with os.fdopen(os.open('.pending', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd), 'wb') as dst:
        digest = copy(archive, dst, length)
        os.fsync(dst.fileno())
    os.link('.pending', f'{key}.{digest}', src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    os.unlink('.pending', dir_fd=fd)
    os.fsync(fd)
