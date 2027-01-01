"""Odświeżanie okna FreeRDP po powrocie do niego."""

from kvimo.core import repaint as o


def test_return_after_longer_break_asks_for_full_picture() -> None:
    w = o.Watch()
    assert not w.event(o.FOCUS_IN, 0, 1.0)            # pierwsze wejście do okna
    w.event(o.FOCUS_OUT, 0, 10.0)
    assert w.event(o.FOCUS_IN, 0, 10.0 + o.AWAY_S)
    assert not w.due(12.0) and w.due(12.2)            # potem kilka rysowań i koniec
    assert w.due(20.0) and not w.due(30.0)


def test_short_break_and_keyboard_grab_do_not_refresh() -> None:
    w = o.Watch()
    w.event(o.FOCUS_OUT, 0, 10.0)
    assert not w.event(o.FOCUS_IN, 0, 10.5)
    w.event(o.FOCUS_OUT, o.GRAB_MODES[0], 20.0)
    assert not w.event(o.FOCUS_IN, o.GRAB_MODES[1], 40.0)
    assert not w.due(50.0)


def test_lost_drawing_is_repeated() -> None:
    w = o.Watch()
    assert not w.event(o.EXPOSE, 0, 1.0)              # bez proszenia Windows
    assert w.due(1.0 + o.REDRAW_AFTER_S[0])
