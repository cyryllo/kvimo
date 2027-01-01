"""Odświeża okno FreeRDP po powrocie do niego. Uruchamiane obok: repaint.py <numer procesu FreeRDP>

CO: pilnuje okna i gdy użytkownik do niego wraca, prosi FreeRDP o pełny obraz.

DLACZEGO: po dłuższej pracy w innym oknie w FreeRDP zostają czasem czarne prostokąty, które
znikają dopiero po zminimalizowaniu i przywróceniu okna. Do tego FreeRDP (3.15 i 3.34.1) pomija
rysowanie, gdy akurat odbiera obraz z Windows. Nie ma na to opcji, więc wysyłamy oknu te same
zdarzenia, które dostaje przy minimalizacji i przywróceniu. Samo okno się nie rusza.

DLACZEGO osobny proces: błąd Xlib domyślnie kończy cały program, a to ma nie ruszać głównego.
"""

from __future__ import annotations

import ctypes
import os
import select
import sys
import time
from ctypes import POINTER, byref, c_int, c_long, c_uint, c_ulong, c_void_p

# Numery zdarzeń i masek z X11/X.h.
FOCUS_IN, FOCUS_OUT, EXPOSE, DESTROY, UNMAP, MAP = 9, 10, 12, 17, 18, 19
EXPOSURE_MASK, STRUCTURE_MASK, FOCUS_MASK = 1 << 15, 1 << 17, 1 << 21
GRAB_MODES = (1, 2)            # przechwycenie klawiatury, a nie zmiana okna

AWAY_S = 2.0                   # krótsze wyjścia z okna pomijamy
REDRAW_AFTER_S = (0.1, 0.4, 1.0)   # kilka razy, bo FreeRDP może akurat pominąć rysowanie


class _Any(ctypes.Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int), ("display", c_void_p),
                ("window", c_ulong)]


class _Focus(ctypes.Structure):
    _fields_ = [*_Any._fields_, ("mode", c_int), ("detail", c_int)]


class _Expose(ctypes.Structure):
    _fields_ = [*_Any._fields_, ("x", c_int), ("y", c_int), ("width", c_int), ("height", c_int),
                ("count", c_int)]


class _Map(ctypes.Structure):       # to samo dla UnmapNotify
    _fields_ = [*_Any._fields_, ("mapped", c_ulong), ("flag", c_int)]


class _Event(ctypes.Union):
    _fields_ = [("any", _Any), ("focus", _Focus), ("expose", _Expose), ("map", _Map),
                ("pad", c_long * 24)]


_HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)
_ignore = _HANDLER(lambda display, event: 0)     # okno mogło właśnie zniknąć


class Window:
    """Okno jednego procesu FreeRDP, przez osobne połączenie z X11 (także Xwayland)."""

    def __init__(self, pid: int) -> None:
        x = self._x = ctypes.CDLL("libX11.so.6")
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.restype = c_ulong
        x.XDefaultRootWindow.argtypes = [c_void_p]
        x.XInternAtom.restype = c_ulong
        x.XInternAtom.argtypes = [c_void_p, ctypes.c_char_p, c_int]
        x.XQueryTree.argtypes = [c_void_p, c_ulong, POINTER(c_ulong), POINTER(c_ulong),
                                 POINTER(POINTER(c_ulong)), POINTER(c_uint)]
        x.XGetWindowProperty.argtypes = [c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong,
                                         POINTER(c_ulong), POINTER(c_int), POINTER(c_ulong),
                                         POINTER(c_ulong), POINTER(POINTER(c_ulong))]
        x.XGetGeometry.argtypes = [c_void_p, c_ulong, POINTER(c_ulong), POINTER(c_int), POINTER(c_int),
                                   POINTER(c_uint), POINTER(c_uint), POINTER(c_uint), POINTER(c_uint)]
        x.XFree.argtypes = [c_void_p]
        x.XSelectInput.argtypes = [c_void_p, c_ulong, c_long]
        x.XSendEvent.argtypes = [c_void_p, c_ulong, c_int, c_long, POINTER(_Event)]
        x.XSync.argtypes = [c_void_p, c_int]
        x.XPending.argtypes = [c_void_p]
        x.XNextEvent.argtypes = [c_void_p, POINTER(_Event)]
        x.XConnectionNumber.argtypes = [c_void_p]
        x.XSetErrorHandler.argtypes = [_HANDLER]
        x.XSetErrorHandler.restype = c_void_p
        self._d = x.XOpenDisplay(None)
        if not self._d:
            raise OSError("brak ekranu X11")
        x.XSetErrorHandler(_ignore)
        self._root = x.XDefaultRootWindow(self._d)
        self._pid_atom = x.XInternAtom(self._d, b"_NET_WM_PID", 0)
        self._pid = pid
        self.id = 0

    # --- szukanie okna ---

    def _children(self, window: int) -> list[int]:
        root, parent, kids, n = c_ulong(), c_ulong(), POINTER(c_ulong)(), c_uint()
        if not self._x.XQueryTree(self._d, window, byref(root), byref(parent), byref(kids), byref(n)):
            return []
        found = [kids[i] for i in range(n.value)]
        if kids:
            self._x.XFree(kids)
        return found

    def _owner(self, window: int) -> int:
        kind, fmt, n, left, data = c_ulong(), c_int(), c_ulong(), c_ulong(), POINTER(c_ulong)()
        self._x.XGetWindowProperty(self._d, window, self._pid_atom, 0, 1, 0, 0, byref(kind), byref(fmt),
                                   byref(n), byref(left), byref(data))
        if not data:
            return 0
        pid = data[0] if n.value and fmt.value == 32 else 0
        self._x.XFree(data)
        return pid

    def find(self) -> bool:
        """Menedżer okien wkłada okna w swoje ramki, stąd szukanie w głąb."""
        level = [self._root]
        for _ in range(4):
            level = [k for w in level for k in self._children(w)]
            for w in level:
                if self._owner(w) == self._pid:
                    self.id = w
                    self._x.XSelectInput(self._d, w, EXPOSURE_MASK | STRUCTURE_MASK | FOCUS_MASK)
                    self._x.XSync(self._d, 0)
                    return True
        return False

    # --- zdarzenia ---

    def events(self, timeout: float) -> list[_Event]:
        if not self._x.XPending(self._d):
            select.select([self._x.XConnectionNumber(self._d)], [], [], max(0.0, timeout))
        found = []
        while self._x.XPending(self._d):
            event = _Event()
            self._x.XNextEvent(self._d, byref(event))
            found.append(event)
        return found

    def _send(self, event: _Event) -> None:
        event.any.display, event.any.window = self._d, self.id
        # Maska 0: zdarzenie dostaje tylko właściciel okna, czyli FreeRDP (my też nie).
        self._x.XSendEvent(self._d, self.id, 0, 0, byref(event))
        self._x.XSync(self._d, 0)

    def refresh(self) -> None:
        """Jak minimalizacja i przywrócenie: Windows przysyła cały obraz od nowa."""
        for kind in (UNMAP, MAP):
            self._send(_Event(map=_Map(type=kind, mapped=self.id)))

    def redraw(self) -> None:
        """FreeRDP rysuje całe okno z tego, co już ma."""
        root, x, y, w, h, b, depth = c_ulong(), c_int(), c_int(), c_uint(), c_uint(), c_uint(), c_uint()
        if self._x.XGetGeometry(self._d, self.id, byref(root), byref(x), byref(y), byref(w), byref(h),
                                byref(b), byref(depth)):
            self._send(_Event(expose=_Expose(type=EXPOSE, width=w.value, height=h.value)))


class Watch:
    """Kiedy odświeżać. Bez X11, żeby dało się to sprawdzić testem."""

    def __init__(self) -> None:
        self._left: float | None = None
        self._redraws: list[float] = []

    def event(self, kind: int, mode: int, now: float) -> bool:
        """Zapamiętuje zdarzenie. True: poproś Windows o cały obraz."""
        full = False
        if kind == FOCUS_OUT and mode not in GRAB_MODES:
            self._left = now
        elif kind == FOCUS_IN and mode not in GRAB_MODES:
            full = self._left is not None and now - self._left >= AWAY_S
            self._left = None
        if full or kind == EXPOSE:
            self._redraws = [now + s for s in REDRAW_AFTER_S]
        return full

    def due(self, now: float) -> bool:
        """Czy teraz narysować okno."""
        late = [t for t in self._redraws if t <= now]
        self._redraws = [t for t in self._redraws if t > now]
        return bool(late)

    def wait(self, now: float) -> float:
        return min([t - now for t in self._redraws], default=5.0)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def main(pid: int) -> int:
    window = Window(pid)
    while _alive(pid):
        # Okno pojawia się dopiero po połączeniu.
        if not window.find():
            time.sleep(0.5)
            continue
        watch = Watch()
        while _alive(pid):
            events = window.events(watch.wait(time.monotonic()))
            if any(e.any.type == DESTROY for e in events):
                break
            for e in events:
                if watch.event(e.any.type, e.focus.mode, time.monotonic()):
                    window.refresh()
            if watch.due(time.monotonic()):
                window.redraw()
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
