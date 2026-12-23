"""Private files and folders (FR-S13): only their owner can read them, and a file is written whole or not at all."""
import os
import stat
import tempfile
import time
from pathlib import Path

REPLACE_TRIES = 10  # on Windows, `os.replace` fails while another process (the page, `status`) has the file open
REPLACE_WAIT_S = 0.05


def write_private(path, content, os_name=os.name, sleep=time.sleep):
    """Write `content` (text or bytes) so that a reader sees the old file or the new one, also after a power cut.

    It goes to a new file beside it, to the disk, and then takes the place of the old one, whose link is not followed. On
    Windows a file that another process has open is tried again, `REPLACE_TRIES` times in all. On any failure the old file
    stays, nothing else is left and the error is raised."""
    path = Path(path)
    data = content.encode("utf-8") if isinstance(content, str) else content  # before anything is made
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))  # mode 0600
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        tries = REPLACE_TRIES if os_name == "nt" else 1
        for attempt in range(1, tries + 1):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == tries:
                    raise
                sleep(REPLACE_WAIT_S)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    _sync(path.parent)


def _sync(folder):
    """Make the new name itself last (a folder cannot be opened this way on Windows)."""
    try:
        descriptor = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _tighten(folder):
    """Make an existing folder owner-only, if the user owns it; never fail the run."""
    try:
        info = os.lstat(folder)
        if stat.S_ISLNK(info.st_mode):
            return
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            return
        os.chmod(folder, 0o700)
    except OSError:
        pass


def make_private_folder(path, root=None):
    """Create the folder readable by its owner only, where the system allows it.

    With `root`, an existing folder from `root` down to `path` is tightened too;
    folders above `root` are never touched."""
    missing = []
    folder = os.path.abspath(path)
    while not os.path.isdir(folder):
        missing.append(folder)
        folder = os.path.dirname(folder)
    created = []
    for made in reversed(missing):
        try:
            os.mkdir(made, 0o700)
        except FileExistsError:
            if not os.path.isdir(made):
                raise
            continue
        created.append(made)
    try:
        for made in created:
            os.chmod(made, 0o700)
    except OSError:
        pass
    if root is not None:
        top = os.path.abspath(root)
        walk = os.path.abspath(path)
        inside = []
        while walk != top:
            parent = os.path.dirname(walk)
            if parent == walk:
                inside = []
                break
            inside.append(walk)
            walk = parent
        else:
            inside.append(top)
        for existing in inside:
            if existing not in created:
                _tighten(existing)
    return path
