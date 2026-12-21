"""Files a reader writes beside the conversion (decoded textures): created once, reused when the bytes match, never
overwritten. Plain Python; readers use it, so it never imports Blender.

A folder of decoded textures may be shared by several levels, may already hold the player's own files, and may
hold an earlier conversion's files that someone has edited since. write_once never replaces any of them: an
existing file with the same bytes is reused as it is, and one with other bytes stops the read with Conflict.

created lists every file write_once created in this process, so cli.py --record can tell the batch runner's cache
which texture files a build wrote (and may own) and which it only reused.
"""
import os

created = []


class Conflict(ValueError):
    """An existing file with other bytes stands where a reader would write."""


def write_once(path, data):
    """Create path holding data. Returns True when it was created, False when it already held exactly these bytes.
    Raises Conflict when it holds anything else; the file is left as it is."""
    path = os.path.abspath(path)
    if os.path.lexists(path):
        if not _same(path, data):
            raise Conflict(f"{os.path.basename(path)} already exists in {os.path.dirname(path)} with other contents "
                           "(an unrelated or edited file, or another source of the same name); Spindle never "
                           "overwrites it: move it away or choose another folder")
        return False
    try:
        with open(path, "xb") as stream:
            stream.write(data)
    except FileExistsError:
        # Made by someone else since the check: compare again rather than overwrite.
        return write_once(path, data)
    except BaseException:
        if os.path.isfile(path):
            os.remove(path)  # our own partial file
        raise
    created.append(path)
    return True


def _same(path, data):
    if not os.path.isfile(path) or os.path.getsize(path) != len(data):
        return False
    with open(path, "rb") as stream:
        return stream.read() == data
