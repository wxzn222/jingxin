"""Publish complete cache values, including when multiple processes share a key."""
import os
import tempfile
import time
from pathlib import Path


def read_text(path, encoding='utf-8'):
    for attempt in range(30):
        try:
            return Path(path).read_text(encoding=encoding)
        except PermissionError:
            if attempt == 29:
                raise
            time.sleep(.01)


def write_text(path, text, encoding='utf-8'):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding=encoding) as stream:
            stream.write(text)
        for attempt in range(100):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 99:
                    raise
                time.sleep(.02)
    finally:
        Path(temporary).unlink(missing_ok=True)
