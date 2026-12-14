import hashlib
import os
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

UA = {"User-Agent": "css-surf-server"}


class SurfError(Exception):
    """A problem with a message meant for the person running the server."""


def say(msg):
    print(msg, flush=True)


def open_url(url, timeout=30, method="GET"):
    if not url.startswith(("https://", "http://")):
        raise SurfError(f"refusing non-http address: {url}")
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA, method=method), timeout=timeout)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url, dest, sha=None, timeout=60):
    """Download to dest, replacing it only once the whole file arrived and matches sha."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with open_url(url, timeout) as r, open(tmp, "wb") as f:
            for block in iter(lambda: r.read(1 << 20), b""):
                f.write(block)
        if sha and sha256(tmp) != sha:
            raise SurfError(f"{url} does not match its expected checksum, not using it")
        os.replace(tmp, dest)
    except OSError as e:
        raise SurfError(f"could not download {url}: {e}") from e
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def write_atomic(path, text, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def untar(archive, dest):
    """Unpack files and folders only, never outside dest. (Python 3.11 on Debian 12 has no extraction filter.)"""
    with tarfile.open(archive) as t:
        members = []
        for m in t.getmembers():
            path = PurePosixPath(m.name)
            if path.is_absolute() or ".." in path.parts or not (m.isreg() or m.isdir()):
                raise SurfError(f"unexpected entry in {Path(archive).name}: {m.name}")
            m.mode = 0o755 if m.isdir() or m.mode & 0o100 else 0o644
            m.uid, m.gid, m.uname, m.gname = os.getuid(), os.getgid(), "", ""
            members.append(m)
        t.extractall(dest, members)
