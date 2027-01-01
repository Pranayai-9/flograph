<h1 align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/logo.png" alt="" width="96">
  <br>
  flograph
</h1>

<p align="center">
  <b>Data work on a canvas, with Python behind every step.</b>
  <br>
  <sub>Read files, clean and join them, and turn them into a dashboard and a web report.<br>One desktop app, one file, no account and no server.</sub>
</p>

<p align="center">
  <a href="https://github.com/redthista/flograph/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/redthista/flograph/tests.yml?branch=master&style=flat-square&label=tests" alt="Test status"></a>
  <a href="https://pypi.org/project/flograph/"><img src="https://img.shields.io/pypi/v/flograph?style=flat-square" alt="Version on PyPI"></a>
  <a href="https://pypi.org/project/flograph/"><img src="https://img.shields.io/badge/python-3.11%2B-blue?style=flat-square" alt="Python 3.11 or later"></a>
  <a href="https://github.com/redthista/flograph/blob/master/LICENSE"><img src="https://img.shields.io/badge/licence-MIT-blue?style=flat-square" alt="MIT licence"></a>
</p>

<p align="center">
  <a href="#get-started">Get started</a> ·
  <a href="https://github.com/redthista/flograph/blob/master/docs/Reference.md">Reference</a> ·
  <a href="https://github.com/redthista/flograph/blob/master/CHANGELOG.md">What's new</a> ·
  <a href="https://github.com/redthista/flograph/issues">Issues</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/canvas.png" alt="The canvas: two files of coffee shop sales, joined, compared with their targets and drawn as charts" width="900">
  <br>
  <sub>A year of four coffee shops: two files come in, a slicer picks the shops, and each shop is compared with its target. The figures are made up.</sub>
</p>

## What you can do with it

### Build a flow by wiring steps together

Drag steps from the library and join them up. Click one and its settings are
on the right, with the table it made underneath. The next run
repeats only the steps that depend on something you changed.

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/build.gif" alt="Three steps added to an empty canvas, each picked from a search box where a wire was let go, then run to draw a chart" width="900">
  <br>
  <sub>Or let go of a wire on empty canvas, type what you want, and the step arrives connected. The film skips the typing of settings.</sub>
</p>

There are 168 steps to start from, found by the words people use: `vlookup`
finds Join, and `remove duplicates` finds Duplicate Row Filter.

| For | Steps |
|---|---|
| **Files** | CSV, Excel, JSON, Parquet, SQLite and PDF, one at a time or a folder at once |
| **Databases and web** | SQL Query and SQL Write, DuckDB, HTTP Request, Dataiku |
| **Tables** | Join, Group By, Pivot, Filter, formulas, missing values, fuzzy matching, and a spreadsheet you can type in |
| **Charts** | 28 kinds of Plotly chart, matplotlib, Gantt charts, cards and formatted tables |
| **Models** | Train, test and predict with scikit-learn |
| **Controls** | Sliders, dates, dropdowns, tick lists and forms |

### Open any step and it's Python

No step is a closed box. Each is a short script you can read, change or copy,
and your own steps work exactly like the ones that come with flograph.

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/code.png" alt="The Group By step selected, with its Python code beside the canvas" width="900">
  <br>
  <sub>The Group By step, opened. Change it and press Apply, and this step uses your version.</sub>
</p>

A whole step can be as short as this:

```python
"""Adds a column with VAT."""
NODE = {
    "label": "Add VAT",
    "category": "Transform",
    "version": "1.0",
    "inputs": [("table", "dataframe")],
    "outputs": [("result", "dataframe")],
}
PARAMS = [{"name": "rate", "type": "float", "default": 0.2}]


def run(ctx, table):
    gross = table["net"] * (1 + ctx.params["rate"])
    return {"result": table.assign(gross=gross)}
```

### Turn it into a dashboard

Put cards, charts, tables and slicers on a page and lock it. Whoever uses it
ticks a shop, and every figure on the page follows. They never need to see the
canvas.

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/dashboard.png" alt="A dashboard page with a slicer, two totals, two charts and a table" width="900">
  <br>
  <sub>The same flow as a dashboard.</sub>
</p>

### Send the report as a web page

Write the report in Markdown and name the results you want in it. They are
filled in again on each run. Save it as a web page: one file that opens in any
browser, with no need for flograph or the internet.

Mark a chart or table as `live` and readers can work with it: point at a chart
for its values, or sort and search a table. Tabs, sections that open, and a
list of contents keep a long report easy to read.

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/report.gif" alt="A web report being read: values shown on a chart, a table sorted, tabs changed and a section opened" width="900">
  <br>
  <sub>The same flow as a web report, being read.</sub>
</p>

Pick one of the themes that come with it, or write your own CSS. The charts and
tables take on its colours:

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/report-aurora.png" alt="The same report in the dark Aurora theme" width="445">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/report-studio.png" alt="The same report in the warm Studio theme" width="445">
</p>

What you type is on one side and the finished page on the other, as you write:

<p align="center">
  <img src="https://raw.githubusercontent.com/redthista/flograph/master/docs/images/report-editor.png" alt="The report's Markdown on the left and its web page on the right" width="900">
</p>

For paper, the same report also saves as a PDF, with page sizes, a cover, and
headers and footers.

### Run it without the window

```bash
flograph run sales.flograph --var region=North
```

This runs the flow and saves its reports with nothing on the screen, so
whatever starts your other jobs can start this one too.

### Ask Flo, if you want to

Flo is an optional assistant that builds and changes flows from a sentence.
It's off until you turn it on, and uses a model on your own PC or a service you
have a key for. You choose what it may see, from nothing in your data to all of
it. At *All my data*, that includes columns you have hidden.

## Get started

You need Python 3.11 or later.

```bash
pip install "flograph[plotly,excel,parquet]"
flograph
```

Then open **File ▸ Open Example**, which has 47 finished flows to take apart.
**F1** opens the handbook inside the app.

The names in brackets add Plotly charts, Excel and Parquet files. There are
more for databases, maps, models and so on: they're listed in the
[reference](https://github.com/redthista/flograph/blob/master/docs/Reference.md#install),
and **Tools ▸ Manage Packages** can add them later.

## Is it for you?

| If you use | flograph |
|---|---|
| **Excel** | keeps each step where you can see it, and runs them all again on next month's file |
| **Power BI** | has dashboards and slicers too, with Python inside each step and no account. It has no website to publish to: you send a PDF, a web page or the flow itself |
| **KNIME** and other visual tools | is also a canvas of steps, and every one of its own steps is a Python script you can change |
| **Jupyter** | runs code in the order of its wires, reruns only what changed, and gives you a page for people who don't read code |

**What it isn't.** flograph runs on one PC for one person at a time. Most steps
hold their table in memory, so your data has to fit there. It's tested on
Windows and Linux, but not on macOS.

## Help to make it better

flograph is new, and changes often. Bug reports and pull requests are both
welcome: the [open issues](https://github.com/redthista/flograph/issues) show
what's wanted, and
[AGENTS.md](https://github.com/redthista/flograph/blob/master/AGENTS.md) has
the rules the code follows. More than 19,000 tests run on every pull request.

## Licence

[MIT](https://github.com/redthista/flograph/blob/master/LICENSE): free to use,
change and share, at home or at work.

<sub>Excel, Power BI, KNIME and Jupyter belong to their owners, who have
nothing to do with flograph.</sub>
