"""The moving pictures in the README: a flow being built, and a web report
being read.

    python scripts/readme_gifs.py [build] [report]   # renews docs/images/

The window of `readme_shots.py`, worked with mouse and key events of its own
and photographed as it goes. The pointer is drawn in afterwards, since the
real one is not there. Needs Pillow, which comes with matplotlib.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from readme_shots import OUT, open_flow, open_window, orders, run

FRAME = 80      # milliseconds a picture stays while something moves


class Film:
    """Pictures of one widget, with the pointer where the last event was."""

    def __init__(self, widget, wait) -> None:
        self.widget, self.wait = widget, wait
        self.frames, self.at, self.pressed = [], None, False

    def shot(self, ms: int = FRAME) -> None:
        from PIL import Image
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

        picture = self.widget.grab().toImage().convertToFormat(
            QImage.Format.Format_RGB888)
        if self.at is not None:
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.pressed:
                painter.setPen(QPen(QColor("#7c5cfc"), 2.5))
                painter.drawEllipse(QPointF(self.at), 13, 13)
            painter.setPen(QPen(QColor("white"), 1.4))
            painter.setBrush(Qt.GlobalColor.black)
            painter.drawPolygon(QPolygonF(
                [QPointF(self.at) + QPointF(x, y) for x, y in (
                    (0, 0), (0, 17), (4, 13.4), (6.8, 19.6), (9.6, 18.4),
                    (6.9, 12.4), (12.4, 12.2))]))
            painter.end()
        new = Image.frombytes(
            "RGB", (picture.width(), picture.height()),
            bytes(picture.constBits()), "raw", "RGB", picture.bytesPerLine())
        if self.frames and self.frames[-1][0].tobytes() == new.tobytes():
            self.frames[-1][1] += ms
        else:
            self.frames.append([new, ms])

    def save(self, name: str) -> None:
        from PIL import Image

        # one set of colours for the whole film, or it flickers
        some = [f for f, _ in self.frames[::max(1, len(self.frames) // 8)]]
        some.append(self.frames[-1][0])
        wide, high = some[0].size
        sheet = Image.new("RGB", (wide, high * len(some)))
        for turn, frame in enumerate(some):
            sheet.paste(frame, (0, high * turn))
        colours = sheet.quantize(255, method=Image.Quantize.MEDIANCUT)
        flat = [f.quantize(palette=colours, dither=Image.Dither.NONE)
                for f, _ in self.frames]
        path = OUT / f"{name}.gif"
        flat[0].save(path, save_all=True, append_images=flat[1:], loop=0,
                     duration=[ms for _, ms in self.frames], optimize=False)
        print(f"saved {path}: {len(flat)} pictures, "
              f"{sum(ms for _, ms in self.frames) / 1000:.0f} s, "
              f"{path.stat().st_size // 1024} KB", flush=True)


class Hand:
    """Moves and presses on one widget, filming each step."""

    def __init__(self, film: Film, target) -> None:
        self.film, self.target = film, target

    def _send(self, kind: str, at) -> None:
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication

        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        local = self.target.mapFrom(self.film.widget, at) \
            if self.target is not self.film.widget else at
        QApplication.sendEvent(self.target, QMouseEvent(
            getattr(QEvent.Type, kind), QPointF(local),
            QPointF(self.target.mapToGlobal(local)),
            none if kind == "MouseMove" else left,
            left if self.film.pressed else none,
            Qt.KeyboardModifier.NoModifier))

    def move(self, to, steps: int = 8) -> None:
        start = self.film.at or to
        for turn in range(1, steps + 1):
            part = turn / steps
            part = part * part * (3 - 2 * part)     # gently off and on
            self.film.at = start + (to - start) * part
            self._send("MouseMove", self.film.at)
            self.film.wait(0.04)
            self.film.shot()

    def press(self) -> None:
        self.film.pressed = True
        self._send("MouseButtonPress", self.film.at)
        self.film.wait(0.04)
        self.film.shot(140)

    def release(self) -> None:
        self.film.pressed = False
        self._send("MouseButtonRelease", self.film.at)
        self.film.wait(0.25)
        self.film.shot(200)

    def click(self) -> None:
        self.press()
        self.release()


def film_build(tmp: Path) -> None:
    """Three steps, each picked from what the last one's wire offers."""
    window, _registry, wait = open_window(tmp, 1120, 620)
    from PySide6.QtCore import QPoint, QRectF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton

    from flograph.ui.canvas import view as canvas_view

    data = tmp / "Coffee shops" / "orders.csv"
    data.parent.mkdir()
    data.write_text(orders(), encoding="utf-8")
    view, graph, scene = window.view, window.graph, window.scene
    popup = window._palette_popup
    # part of the window here, so that it is in the picture
    popup.setParent(window, Qt.WindowType.Widget)
    place = popup.move
    popup.move = lambda at: place(window.mapFromGlobal(at))
    for dock in (window.library_dock, window.editor_dock,
                 window.inspector_dock):
        dock.hide()
    window.resizeDocks([window.properties_dock], [330], Qt.Orientation.Horizontal)
    wait(0.5)
    view.fitInView(QRectF(-50, -170, 800, 440),
                   Qt.AspectRatioMode.KeepAspectRatio)
    wait(0.5)
    film = Film(window, wait)
    hand = Hand(film, view.viewport())
    # the canvas ends a drag when no button is down, and asks the real mouse
    canvas_view.held_mouse_buttons = lambda: (
        Qt.MouseButton.LeftButton if film.pressed else Qt.MouseButton.NoButton)

    def spot(x: float, y: float) -> QPoint:
        return view.viewport().mapTo(window, view.mapFromScene(x, y))

    def pick(words: str) -> None:
        popup.raise_()
        wait(0.1)
        film.shot(450)
        box = popup._search
        for letter in words:
            QTest.keyClicks(box, letter)
            wait(0.03)
            film.shot(110)
        film.shot(550)
        QTest.keyClick(box, Qt.Key.Key_Return)
        wait(0.3)
        film.shot(300)

    def last():
        return list(graph.nodes.values())[-1]

    def put(called: str, **params) -> None:
        node = last()
        graph.set_label(node.id, called)
        for name, value in params.items():
            graph.set_param(node.id, name, value)
        scene.clearSelection()          # its settings come up beside it
        scene.node_items[node.id].setSelected(True)
        wait(0.6)
        film.shot(1300)

    def pull(node, x: float, y: float) -> None:
        """Drag from the step's first output and let go at (x, y)."""
        pin = next(iter(scene.node_items[node.id].output_ports.values()))
        at = pin.mapToScene(pin.boundingRect().center())
        hand.move(spot(at.x(), at.y()))
        hand.press()
        hand.move(spot(x, y), 10)
        hand.release()

    film.at = spot(200, 200)
    film.shot(500)
    hand.move(spot(-10, 20))
    view.palette_requested.emit(view.mapToScene(
        view.viewport().mapFrom(window, film.at)), window.mapToGlobal(film.at))
    pick("csv")
    put("Orders", path=str(data), parse_dates="month")
    pull(last(), 190, 20)
    pick("group by")
    put("By month", by="month, shop", results="revenue = sum of revenue")
    pull(last(), 320, -120)
    pick("show plotly")
    put("Revenue by month", kind="line", x="month", y="revenue", color="shop",
        width=370, height=290, template="plotly_white", color_sequence="Safe",
        hide_legend_title=True, legend_pos="top", axis_titles="hide both",
        margin="60,20,40,30", y_format=",.0f")
    button = next(b for b in window.findChildren(QAbstractButton)
                  if b.isVisible() and "Run All" in b.text())
    hand.move(button.mapTo(window, button.rect().center()), 12)
    film.pressed = True
    film.shot(160)
    film.pressed = False
    run(window, wait)
    film.shot(300)
    wait(3)
    film.shot(3500)
    film.save("build")


def film_report(tmp: Path) -> None:
    """Point at a chart, sort a table, change a tab, open a section."""
    window, registry, wait = open_window(tmp, 1180, 800)
    from PySide6.QtCore import QPoint
    from PySide6.QtWebEngineWidgets import QWebEngineView

    open_flow(window, registry, wait, tmp)
    window.page_bar.select_page("report")
    window.graph.set_page_view_mode("report", True)
    wait(6)
    web = next(w for w in window.findChildren(QWebEngineView) if w.isVisible())
    film = Film(web, wait)
    hand = Hand(film, web.focusProxy())

    def ask(script: str):
        got = []
        web.page().runJavaScript(f"JSON.stringify({script})", got.append)
        wait(5, lambda: bool(got))
        return json.loads(got[0]) if got and got[0] else None

    def spot(find: str) -> QPoint:
        """The middle of the element that `find`, a script, comes to."""
        x, y = ask(f"(() => {{const r = ({find}).getBoundingClientRect();"
                   "return [r.left + r.width / 2, r.top + r.height / 2]})()")
        return QPoint(int(x), int(y))

    def saying(tag: str, words: str) -> str:
        return (f"[...document.querySelectorAll({tag!r})].find("
                f"e => e.textContent.trim().startsWith({words!r}))")

    def scroll(to: str) -> None:
        goal = ask(f"Math.round(({to}).getBoundingClientRect().top"
                   " + scrollY - 60)")
        here = ask("Math.round(scrollY)")
        for turn in range(1, 9):
            web.page().runJavaScript(
                f"scrollTo({{top: {here + (goal - here) * turn / 8}, "
                "behavior: 'instant'})")
            wait(0.06)
            film.shot()
        wait(0.3)

    left, top, wide, high = ask(
        "(() => {const r = document.querySelector('.js-plotly-plot .nsewdrag')"
        ".getBoundingClientRect(); return [r.left, r.top, r.width, r.height]"
        "})()")
    film.at = QPoint(int(left + wide * 0.3), int(top + high * 1.3))
    film.shot(900)
    for across, down, still in ((0.36, 0.14, 700), (0.545, 0.06, 900),
                                (0.545, 0.9, 1100)):
        hand.move(QPoint(int(left + wide * across), int(top + high * down)), 9)
        wait(0.3)
        film.shot(still)
    scroll(saying("h2", "Against target"))
    film.shot(400)
    for heading, still in (("Against target", 900), ("Against target", 1100)):
        hand.move(spot(saying("th", heading)), 7)
        hand.click()
        wait(0.2)
        film.shot(still)
    for tab in ("Station", "University"):
        hand.move(spot(saying("button, [role=tab], label", tab)), 7)
        hand.click()
        film.shot(800)
    hand.move(spot(saying("summary", "Where the figures")), 7)
    hand.click()
    wait(0.4)
    film.shot(1600)
    film.save("report")


def main(names: list) -> int:
    films = {"build": film_build, "report": film_report}
    for name in names or films:
        with tempfile.TemporaryDirectory(prefix="flograph-readme-",
                                         ignore_cleanup_errors=True) as tmp:
            films[name](Path(tmp))
    sys.stdout.flush()
    os._exit(0)         # a web page that is still open may hold Python up


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
