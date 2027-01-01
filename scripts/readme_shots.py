"""The pictures in the README: one made-up flow, photographed as a canvas, a
dashboard and a report.

    python scripts/readme_shots.py            # renews docs/images/

The flow is made here and its figures are made up, so the pictures can be
renewed whenever the window changes. Nothing real is touched: settings, the
user folder and the keys point at a throwaway folder, and the window is never
on the screen.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
SHOPS = {"Harbour": 1.25, "Old Town": 1.0, "Station": 0.82, "University": 0.7}
PRODUCTS = {"Coffee": (900, 3.4), "Food": (420, 5.2), "Beans": (90, 11.0)}
THEME = "Dashboard"     # the report's, one of css_themes.LIVE_THEMES
TARGETS = {"Harbour": 92000, "Old Town": 78000, "Station": 58000,
           "University": 56000}


def orders() -> str:
    """A year of four coffee shops. The university is quiet in summer."""
    lines = ["month,shop,product,orders,revenue"]
    for at, (shop, size) in enumerate(SHOPS.items()):
        for month in range(1, 13):
            season = 1 + 0.18 * math.cos((month - 12) * math.pi / 6)
            if shop == "University":
                season *= 0.45 if month in (7, 8) else 1.15
            if shop == "Harbour":
                season = 1 + 0.25 * math.cos((month - 7) * math.pi / 6)
            for turn, (product, (count, price)) in enumerate(PRODUCTS.items()):
                wobble = 1 + 0.06 * math.sin(3 * month + 5 * at + 2 * turn)
                sold = round(count * size * season * wobble)
                lines.append(f"2026-{month:02}-01,{shop},{product},{sold},"
                             f"{round(sold * price)}")
    return "\n".join(lines) + "\n"


REPORT = """# Coffee shops in 2026

The four shops took **£![[Revenue]]** from **![[Orders taken]]** orders.
Harbour earns most in summer, when the visitors come, and beat its target. So
did Station. Old Town and University, which empties in July, ended just below
theirs.

## Revenue by month

![[Revenue by month|live|ratio=3.4]]

## Against target

```columns 3 2
![[Against target|live]]

---

![[What sells|live|ratio=2]]
```

## Each shop in words

::: tabs Shop
== Harbour
Busiest in July, and **1.6% above** its target for the year.
== Old Town
Steady from autumn to spring, and **4.1% below** its target.
== Station
The commuters' shop: hardly a quiet month, and **5.9% above** its target.
== University
Nearly empty in July and August, and **2.0% below** its target.
:::

::: details Where the figures come from
Two files: the orders of each shop by month, and its target for the year.
:::
"""


def build(registry, folder: Path):
    from flograph.core.graph import Graph, Page, Tile
    from flograph.core.web_layout import WebSettings
    from flograph.ui.report.css_themes import LIVE_THEMES

    (folder / "orders.csv").write_text(orders(), encoding="utf-8")
    (folder / "targets.csv").write_text("shop,target\n" + "".join(
        f"{shop},{target}\n" for shop, target in TARGETS.items()),
        encoding="utf-8")
    graph = Graph()

    def add(type_id, called, at, /, *above, **params):
        node = graph.add_node(registry.instantiate(f"flograph.{type_id}"))
        graph.set_label(node.id, called)
        graph.move_node(node.id, at)
        for name, value in params.items():
            graph.set_param(node.id, name, value)
        for port, source in zip(node.spec.inputs, above):
            graph.connect(source.id, source.spec.outputs[0].name, node.id,
                          port.name)
        return node

    chart = {"template": "plotly_white", "color_sequence": "Safe",
             "hide_legend_title": True, "legend_pos": "top",
             "axis_titles": "hide both", "margin": "60,20,40,30",
             "y_format": ",.0f"}
    sales = add("io.read_csv", "Orders", (0, 130),
                path=str(folder / "orders.csv"), parse_dates="month")
    goals = add("io.read_csv", "Targets", (0, 520),
                path=str(folder / "targets.csv"))
    pick = add("viz.slicer", "Shops", (140, 40), sales, column="shop",
               selected=json.dumps(list(SHOPS)), width=200, height=220)
    months = add("transform.group_by", "By month", (430, 130), pick,
                 by="month, shop", results="revenue = sum of revenue")
    line = add("viz.show_plotly", "Revenue by month", (600, -70), months,
               kind="line", x="month", y="revenue", color="shop", width=660,
               height=330, **chart)
    shops = add("transform.group_by", "By shop", (430, 390), pick, by="shop",
                results="revenue = sum of revenue\norders = sum of orders")
    both = add("transform.join", "Add targets", (560, 390), shops, goals,
               on="shop")
    gap = add("transform.expression", "Compare", (690, 390), both,
              expressions="against = revenue / target - 1")
    table = add("viz.show_table", "Against target", (830, 300), gap, width=430,
                height=190, format_rules=(
                    "shop label Shop\nshop, target width 80\n"
                    "revenue width 150\nagainst width 105\n"
                    "revenue label Revenue\nrevenue format £,.0f\n"
                    "revenue bar blue\n"
                    "target label Target\ntarget format £,.0f\n"
                    "against label \"Against target\"\n"
                    "against format +.1%\n"
                    "against >= 0 => fg green, bold\n"
                    "against < 0 => fg red, bold\nhide orders"))
    money = add("viz.card", "Revenue", (430, -220), pick, column="revenue",
                label="Revenue (£)", format=",.0f", width=220, height=110)
    count = add("viz.card", "Orders taken", (690, -220), pick, column="orders",
                label="Orders", format=",.0f", width=220, height=110)
    bars = add("viz.show_plotly", "What sells", (600, 530), pick, kind="bar",
               x="shop", y="revenue", color="product", summarise="sum",
               barmode="stack", width=660, height=260, **chart)

    board = graph.add_page(Page(id="board", title="Dashboard",
                                view_mode=True, fit_to_window=True))
    for node, rect in ((pick, (0, 0, 250, 230)), (money, (0, 245, 250, 215)),
                       (count, (0, 475, 250, 215)),
                       (line, (265, 0, 875, 385)),
                       (table, (265, 400, 470, 290)),
                       (bars, (750, 400, 390, 290))):
        graph.add_tile(board.id, Tile(
            id=f"tile-{node.id}", node_id=node.id, rect=rect,
            port=node.spec.outputs[0].name))
    graph.add_page(Page(id="report", title="Year report", kind="report",
                        body=REPORT, custom_css=LIVE_THEMES[THEME],
                        preview_mode="web", web=WebSettings(sidebar="open")))
    return graph, gap, shops


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="flograph-readme-",
                                     ignore_cleanup_errors=True) as tmp:
        shoot(Path(tmp))
    sys.stdout.flush()
    os._exit(0)         # a web page that is still open may hold Python up


def open_window(tmp: Path, width: int, height: int):
    """(window, registry, wait): flograph on settings of its own, drawn but
    never on the screen."""
    os.environ.update(FLOGRAPH_USER_DIR=str(tmp / "user"),
                      FLOGRAPH_KEYS="file", FLOGRAPH_SCHEDULER="off")
    sys.path.insert(0, str(ROOT / "src"))

    from PySide6 import QtCore
    from PySide6.QtCore import QSettings, Qt

    class Own(QSettings):       # setPath leaves the registry in use on Windows
        def __init__(self, *_args, **_kwargs) -> None:
            super().__init__(str(tmp / "settings.ini"),
                             QSettings.Format.IniFormat)
    QtCore.QSettings = Own
    from PySide6.QtWidgets import QApplication

    from flograph.core import NodeRegistry
    from flograph.ui import theme
    from flograph.ui.mainwindow import MainWindow

    app = QApplication(sys.argv[:1])
    theme.apply_theme(app, "studio")
    registry = NodeRegistry()
    registry.load_builtins()
    window = MainWindow(registry)
    window.confirm_close = False
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(width, height)
    window.show()
    window.view.minimap.hide()          # it would cover a chart
    window.keep = app                   # as long as the window lives

    def wait(seconds: float, until=lambda: False) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            app.processEvents()
            time.sleep(0.01)
    return window, registry, wait


def run(window, wait) -> None:
    window.engine.run_all()
    wait(0.5)
    wait(30, lambda: not window.engine.running)


def open_flow(window, registry, wait, tmp: Path):
    """The made-up flow, opened in `window` and run."""
    from flograph.core import serialization

    graph, step, grouped = build(registry, tmp)
    project = tmp / "Coffee shops.flograph"
    serialization.save(graph, project)
    window.open_path(str(project), confirm=False)
    wait(1)
    run(window, wait)
    return graph, step, grouped


def shoot(tmp: Path) -> None:
    window, registry, wait = open_window(tmp, 1600, 960)
    from PySide6.QtCore import Qt
    from PySide6.QtWebEngineWidgets import QWebEngineView

    from flograph.ui.editor.code_editor import CodeEditor
    from flograph.ui.report.css_themes import LIVE_THEMES
    from flograph.ui.report.report_page import ReportPage

    def save(name: str) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(OUT / f"{name}.png"))
        print("saved", OUT / f"{name}.png")

    graph, step, grouped = open_flow(window, registry, wait, tmp)
    wait(3)
    scene = window.scene
    scene.clearSelection()
    scene.node_items[step.id].setSelected(True)
    window.view.fit_items(list(scene.node_items.values()))
    wait(3)
    save("canvas")

    scene.clearSelection()
    scene.node_items[grouped.id].setSelected(True)
    window.editor_dock.raise_()
    window.inspector_dock.parentWidget().resizeDocks(
        [window.editor_dock], [760], Qt.Orientation.Horizontal)
    window.library_dock.hide()
    wait(1)
    window.view.fit_items([scene.node_items[node.id] for node in
                           graph.nodes.values() if node.label in (
                               "Shops", "By month", "By shop", "Add targets",
                               "Compare")])
    code = window.findChild(CodeEditor)
    line = code.document().find("def run(").blockNumber()
    code.verticalScrollBar().setValue(line - 2)
    wait(3)
    save("code")
    window.library_dock.show()
    window.page_bar.select_page("board")
    wait(4)
    save("dashboard")

    # the report as it is written, then as it is read, in two more themes
    # (readme_gifs.py films it in its own)
    window.page_bar.select_page("report")
    wait(5)
    save("report-editor")
    window.graph.set_page_view_mode("report", True)
    for look, name in (("Aurora", "report-aurora"),
                       ("Studio", "report-studio")):
        window.graph.set_page_custom_css("report", LIVE_THEMES[look])
        for shown in window.findChildren(ReportPage):
            shown.refresh_preview()
        wait(4)
        for web in window.findChildren(QWebEngineView):
            if web.isVisible():
                web.page().runJavaScript("scrollTo(0, 0)")
        wait(1)
        save(name)


if __name__ == "__main__":
    raise SystemExit(main())
