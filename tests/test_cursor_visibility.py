# -*- coding: utf-8 -*-
"""Cursor visibility API adapter and automatic passthrough state tests."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from pet import vision
class FakeUser32:
    def __init__(self, flags=0, result=1, error=None):
        self.flags = flags
        self.result = result
        self.error = error
        self.seen_size = None
        self.GetCursorInfo = _FakeFunction(self._get_cursor_info)

    def _get_cursor_info(self, pointer):
        if self.error:
            raise self.error
        self.seen_size = pointer._obj.cbSize
        pointer._obj.flags = self.flags
        return self.result


class _FakeFunction:
    def __init__(self, function):
        self.function = function
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.function(*args)


@pytest.mark.parametrize(
    ('flags', 'expected'),
    [
        (vision.CURSOR_SHOWING, 'SHOWING'),
        (0, 'HIDDEN'),
        (vision.CURSOR_SUPPRESSED, 'SUPPRESSED'),
        (vision.CURSOR_SHOWING | vision.CURSOR_SUPPRESSED, 'SHOWING'),
    ],
)
def test_get_cursor_visibility_maps_flags(monkeypatch, flags, expected):
    monkeypatch.setattr(vision.sys, 'platform', 'win32')
    user32 = FakeUser32(flags=flags)

    assert vision.get_cursor_visibility(user32) == expected
    assert user32.seen_size == vision.ctypes.sizeof(vision._CursorInfo)


@pytest.mark.parametrize('user32', [FakeUser32(result=0), FakeUser32(error=OSError())])
def test_get_cursor_visibility_failures_are_unknown(monkeypatch, user32):
    monkeypatch.setattr(vision.sys, 'platform', 'win32')
    assert vision.get_cursor_visibility(user32) == 'UNKNOWN'


def test_get_cursor_visibility_non_windows_does_not_access_user32(monkeypatch):
    monkeypatch.setattr(vision.sys, 'platform', 'linux')
    assert vision.get_cursor_visibility(SimpleNamespace()) == 'UNKNOWN'
