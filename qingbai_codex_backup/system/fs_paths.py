r"""Windows extended-length filesystem paths, while keeping UI/DB paths readable.
No registry changes. URI serialization stays standard; only OS calls use \\?\.
"""
import os
from pathlib import Path as NativePath


def display_path(value):
    value = str(value)
    if os.name == 'nt':
        if value[:8].lower() == '\\\\?\\unc\\':
            return '\\\\' + value[8:]
        if value.startswith('\\\\?\\'):
            return value[4:]
    return value


def filesystem_path(value):
    text = str(value)
    if os.name != 'nt':
        return text
    text = os.path.abspath(text)
    if text.startswith('\\\\?\\'):
        return text
    if text.startswith('\\\\'):
        return '\\\\?\\UNC\\' + text[2:]
    return '\\\\?\\' + text


if os.name == 'nt':
    class Path(type(NativePath())):
        """Normal strings for metadata, extended strings at the filesystem boundary."""
        def __fspath__(self):
            return filesystem_path(str(self))

        def resolve(self, strict=False):
            return type(self)(display_path(super().resolve(strict=strict)))

        def as_uri(self):
            return NativePath(str(self)).as_uri()

        def glob(self, pattern, *, case_sensitive=None, recurse_symlinks=False):
            # pathlib's glob uses str(root) instead of os.fspath(root).
            native = NativePath(os.fspath(self))
            for result in native.glob(pattern,case_sensitive=case_sensitive,recurse_symlinks=recurse_symlinks):
                yield type(self)(display_path(result))

        def iterdir(self):
            for result in NativePath(os.fspath(self)).iterdir():
                yield type(self)(display_path(result))
else:
    Path = NativePath
