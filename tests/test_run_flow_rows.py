"""Run Flow with a table wired to it: one run of the child, and one report, for
each row. `engine.flow_rows` is the half in the step, `engine.rows_run` the one
in the child process."""
import datetime
import html
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import psutil
import pytest
from PySide6.QtGui import QFontDatabase

from flograph import sources
from flograph.core import NodeRegistry, compile_run, dates
from flograph.core.varlinks import substitute_params
from flograph.engine import ExecutionEngine, flow_rows, report_export, runlog
from flograph.sources import Reading
from tests.conftest import FakeContext
from tests.headless_runs import STEP, Flow
from tests.test_headless_outline import results_of

RUN_FLOW = "flograph.scripting.run_flow"

#: Notes in a file that it ran, and hands on what it has been given.
COUNTS = """
NODE = {"label": "Counts", "category": "Test", "version": "1.0",
        "inputs": [("value", "any", {"optional": True})],
        "outputs": [("out", "any")]}
PARAMS = [{"name": "text", "type": "string", "default": ""},
          {"name": "book", "type": "string", "default": ""}]
def run(ctx, value=None):
    text = ctx.params["text"] or value
    with open(ctx.params["book"], "a", encoding="utf-8") as book:
        print(repr(text), file=book)
    return {"out": text}
"""

#: Does what stands in its place for an odd customer, and works for all others.
ODD_ONE = """
NODE = {"label": "Check", "category": "Test", "version": "1.0",
        "inputs": [("value", "any", {"optional": True})],
        "outputs": [("out", "any")]}
PARAMS = [{"name": "customer", "type": "string", "default": ""}]
def run(ctx, value=None):
    if ctx.params["customer"].startswith("Odd"):
        DO
    return {"out": "to " + ctx.params["customer"]}
"""

FIVE = ["Acme Ltd.", "St. Mary", "Fjord A/S", "Beta: West", "Citrus & Co"]
FILES = ["Acme Ltd.html", "St. Mary.html", "Fjord A-S.html",
         "Beta- West.html" if sys.platform == "win32" else "Beta: West.html",
         "Citrus & Co.html"]


@pytest.fixture(scope="module")
def registry():
    reg = NodeRegistry()
    reg.load_builtins()
    return reg


@pytest.fixture
def flow(qapp, registry, tmp_path, monkeypatch):
    (tmp_path / "work" / "out").mkdir(parents=True)
    flow = Flow(registry, tmp_path / "work")
    for name in ("FLOGRAPH_USER_DIR", "FLOGRAPH_SCHEDULER", "FLOGRAPH_KEYS"):
        monkeypatch.setenv(name, flow.env[name])
    return flow


def run(flow, table, ctx=None, save=True, **params):
    """`(the table that comes out, what was said meanwhile)`."""
    if save:
        flow.save()
    if not isinstance(table, pd.DataFrame):
        table = pd.DataFrame({"customer": table})
    spec = flow.registry.get(RUN_FLOW)
    ctx = ctx or FakeContext()
    ctx.params = {**spec.default_params(), "project": str(flow.path), **params}
    return compile_run(spec.source, "run-flow")(ctx, table=table)["value"], ctx


def letters(flow, text="Dear ${customer}", path="out/${customer}", **params):
    """A child that writes a letter for the customer in its variable."""
    flow.variables("customer = Nobody\nregion = North")
    return flow.text_file(text=text, path=path, **params)


def written(flow):
    return {path.name: path.read_text(encoding="utf-8")
            for path in sorted((flow.folder / "out").iterdir())}


# --------------------------------------------------------- a report for each

def page_with_months(flow, form, **params):
    """A report with one customer's rows of a CSV that has them all."""
    if not QFontDatabase.families():
        pytest.skip("this machine has no fonts to write a report with")
    flow.variables("customer = Citrus & Co")
    sales = flow.folder / "sales.csv"
    sales.write_text("customer,month,amount\n" + "".join(
        f"{name},2026-0{month},{10 * month + at}\n"
        for at, name in enumerate(FIVE) for month in (1, 2, 3)))
    read = flow.add("flograph.io.read_csv", "Read sales", path=str(sales))
    # read twice, the second time would find this
    spoil = flow.step("Spoil", read, script="""
NODE = {"label": "Spoil", "category": "Test", "version": "1.0",
        "inputs": [("table", "dataframe")], "outputs": [("table", "dataframe")]}
PARAMS = [{"name": "path", "type": "string", "default": ""}]
def run(ctx, table):
    with open(ctx.params["path"], "a") as stream:
        stream.write("Acme Ltd.,2027-01,1\\n")
    return {"table": table}
""", path=str(sales))
    one = flow.add("flograph.transform.filter_rows", "One customer", spoil,
                   column="customer", match="equals", value="${customer}")
    flow.add("flograph.viz.show_table", "Months", one)
    return flow.report(flow.page("# Statement\n\n![[Months]]", "Statement"),
                       form, path="out/${customer}", **params)


def test_each_row_has_its_report(flow):
    page_with_months(flow, "HTML")
    table = pd.DataFrame({"customer": FIVE, "contact": list("abcde")},
                         index=[3, 1, 4, 1, 5])
    came, ctx = run(flow, table)
    assert sorted(written(flow)) == sorted(FILES)
    assert list(came.columns) == ["customer", "contact", "report", "status",
                                  "message", "seconds"]
    assert list(came.index) == list(table.index)
    assert [Path(path) for path in came["report"]] == [
        flow.folder / "out" / name for name in FILES]
    assert set(came["status"]) == {"done"} and set(came["message"]) == {""}
    assert (came["seconds"] >= 0).all()
    for name, own in zip(FILES, FIVE):
        page = written(flow)[name]
        assert [each for each in FIVE if html.escape(each) in page] == [own]
        assert "2027-01" not in page        # the data was read once
    # and it is told as it goes
    assert [line.split(",")[0] for line in ctx.logs if " of 5" in line] == [
        f"{n} of 5" for n in range(1, 6)]
    assert ctx.fractions == [0.2, 0.4, 0.6, 0.8, 1.0]
    assert ctx.losses == []


@pytest.fixture
def monthly(flow, tmp_path, monkeypatch):
    """A flow with a list of customers that runs the other one for each, with
    nobody there: `month(names)` gives its record and the notes that stand
    beside the reports then. Without names there is no list."""
    page_with_months(flow, "HTML")
    flow.save()
    (tmp_path / "parent").mkdir()
    parent = Flow(flow.registry, tmp_path / "parent")
    parent.env = flow.env
    monkeypatch.setenv("FLOGRAPH_USER_DIR", flow.env["FLOGRAPH_USER_DIR"])
    customers = parent.folder / "customers.csv"
    parent.add(RUN_FLOW, "Statements", parent.add(
        "flograph.io.read_csv", "Customers", path=str(customers)),
        project=str(flow.path))

    def month(names):
        customers.unlink(missing_ok=True)
        if names:
            customers.write_text("customer\n" + "\n".join(names) + "\n")
        parent.run("--unattended")
        run = runlog.last(parent.path)
        notes = {path.name: path.read_text(encoding="utf-8")
                 for path in (flow.folder / "out").glob("*.txt")}
        assert sorted(Path(note).name for note in run.notes) == sorted(notes)
        return run, notes
    return month


def test_the_old_report_of_a_row_that_failed_has_a_note(flow, monthly):
    run, notes = monthly(FIVE)
    assert run.outcome == "worked" and notes == {}
    assert [(Path(one.path).name, one.of, one.report) for one in run.wrote
            ] == [(name, own, True) for name, own in zip(FILES, FIVE)]

    mary = flow.folder / "out" / "St. Mary.html"
    mary.unlink()
    mary.mkdir()                                # nothing can be saved there
    run, notes = monthly(FIVE[1:])              # and Acme is no customer now
    assert [one.of for one in run.no_report] == ["St. Mary"]
    assert list(notes) == ["St. Mary - NOT UPDATED.txt"]
    mary.rmdir()
    run, notes = monthly(FIVE[1:])
    assert run.outcome == "worked" and notes == {}


def test_all_old_reports_have_a_note_if_nothing_ran(monthly):
    monthly(FIVE)
    monthly(FIVE[1:])
    run, notes = monthly([])
    assert run.outcome == "failed"
    [(name, text)] = notes.items()              # one for the four of them
    assert name == "Reports - NOT UPDATED.txt"
    assert text.startswith("These reports have not been updated.\n")
    assert re.findall(r"^(.+) was due on ", text, re.M) == FILES[1:]
    run, notes = monthly(FIVE[1:3])
    assert notes == {}
    run, notes = monthly([])
    assert sorted(notes) == ["Fjord A-S - NOT UPDATED.txt",
                             "St. Mary - NOT UPDATED.txt"]


def test_a_report_card_has_the_customers_name(flow):
    if not QFontDatabase.families():
        pytest.skip("this machine has no fonts to write a report with")
    flow.variables("customer = Nobody")
    flow.add("flograph.viz.report_card", "Dear", text="Dear ${customer},")
    flow.report(flow.page("![[Dear]]", "Letter"), "HTML", path="out/${customer}")
    run(flow, ["Acme", "Beta"])
    assert {name: re.findall(r"Dear [^<]*", text)[-1]
            for name, text in written(flow).items()} == {
        "Acme.html": "Dear Acme,", "Beta.html": "Dear Beta,"}


def test_it_is_the_report_of_a_run_by_itself(flow):
    page_with_months(flow, "HTML")
    run(flow, FIVE)
    rows = written(flow)
    sales = flow.folder / "sales.csv"
    sales.write_text(sales.read_text().replace("Acme Ltd.,2027-01,1\n", ""))
    alone = flow.run("--var", "customer=Acme Ltd.", save=False)
    assert alone.returncode == 0, alone.stderr

    def content(page):      # but for when each was read
        return re.sub(r"Data read on [^<]*", "", page)
    assert content(written(flow)["Acme Ltd.html"]) == \
        content(rows["Acme Ltd.html"])


def test_what_the_child_read_is_known_here(flow):
    page_with_months(flow, "HTML")
    reading = Reading([])
    began = time.time()
    with reading:
        run(flow, FIVE)
    record = reading.record()
    assert [read["path"] for read in sources.files(record)] == [
        str(flow.folder / "sales.csv")]
    assert record["when"] >= began


# ------------------------------------------------------ columns to variables

def test_a_line_in_variables_takes_any_column(flow):
    flow.variables("customer = Nobody\ntitle = None\nregion = North\nx = y")
    flow.text_file(text="${title}, ${region}, ${x}", path="out/${customer}.txt")
    came, ctx = run(flow, pd.DataFrame({
        "Customer Name": ["Acme", "Beta"], "No.": [7.0, 8.5], "x": [1, 2]}),
        variables="customer = {Customer Name}\n# a remark\n"
                  "title = Statement {No.} for {Customer Name}\nregion=South")
    assert written(flow) == {"Acme.txt": "Statement 7 for Acme, South, 1",
                             "Beta.txt": "Statement 8.5 for Beta, South, 2"}
    assert list(came["report"].map(os.path.basename)) == ["Acme.txt",
                                                          "Beta.txt"]


def test_the_log_says_what_goes_where(flow):
    letters(flow)
    flow.variables("token = sk-live-3b9f39935201aQ7xZt81", "Keys")
    _came, ctx = run(flow, pd.DataFrame({"customer": ["A"], "amount": [1]}))
    said = "\n".join(ctx.logs)
    assert "Set for each row: customer from the column of that name." in said
    assert "The same for every row, as flow.flograph has it: region = North" \
        in said
    assert "only carried along: amount." in said
    assert "sk-live" not in said


def test_no_key_is_in_the_log(flow):
    letters(flow)
    flow.variables("api_key = none")
    _came, ctx = run(flow, ["A"], variables="region = South\n"
                                            "api_key = sk-ant-made-up-1234567")
    assert ("Set for each row: customer from the column of that name; "
            "region = South; api_key = (hidden)." in ctx.logs)
    assert not any("made-up" in line for line in ctx.logs)


def test_a_password_in_a_cell_is_not_in_the_log(flow):
    """Its variable says what it is, and the step that fails says it too."""
    flow.variables("customer = Nobody\ndb_password = none")
    flow.step("Check", script=ODD_ONE.replace("DO", """
        ctx.lost("could not log in with " + ctx.params["customer"][4:])
        raise RuntimeError("no login with " + ctx.params["customer"][4:])
""").replace('if ctx.params["customer"].startswith("Odd")',
             'ctx.lost("log in with " + ctx.params["customer"][4:])\n'
             '    if "Horse" in ctx.params["customer"]'),
        customer="Odd ${db_password}")
    flow.add("flograph.io.write_text", "Letter", flow.add(
        "flograph.input.text", "Dear", value="Dear ${customer}"),
        path="out/${customer}")
    came, ctx = run(flow, pd.DataFrame({
        "customer": ["A", "B", "C"],
        "db_password": ["FAKE-Kettle-73q ", "FAKE-Horse-41z", "FAKE-Spoon-52w"]}))
    assert "no login with <hidden" in came["message"][1]
    said = "\n".join([*ctx.logs, *ctx.losses, *came["message"]])
    assert "log in with <hidden" in said
    assert "1 of 3 cells in db_password has a space" in said
    assert "FAKE" not in said


@pytest.mark.parametrize("into", [
    "{PDF password}", "Your password is {PDF password}",
    "https://hooks.example.com/{PDF password}",
    "sales://accounts_reporting:{PDF password}@db.example/x"])
def test_the_heading_says_that_it_is_a_password(flow, into):
    """And the variable that it is put into does not."""
    flow.variables("open_with = none\ncustomer = Nobody")
    flow.step("Check", script=ODD_ONE.replace("DO", """
        raise RuntimeError("no login with " + ctx.params["customer"][4:])
""").replace('if ctx.params["customer"].startswith("Odd")',
             'ctx.lost("log in with " + ctx.params["customer"][4:])\n'
             '    if "Horse" in ctx.params["customer"]'),
        customer="Odd ${open_with}")
    flow.add("flograph.io.write_text", "Letter", flow.add(
        "flograph.input.text", "Dear", value="Dear ${customer}"),
        path="out/${customer}")
    came, ctx = run(flow, pd.DataFrame({
        "customer": ["A", "B", "C"],
        "PDF password": ["FAKE-Kettle-73q", "FAKE-Horse-41z", " FAKE-Spoon-52w"]}),
        variables=f"open_with = {into}")
    assert list(came["status"]) == ["done", "failed", "done"]
    hidden = into.partition("{PDF password}")[0] + "<hidden"
    assert f"no login with {hidden}" in came["message"][1]
    said = "\n".join([*ctx.logs, *ctx.losses, *came["message"]])
    assert f"log in with {hidden}" in said and "1 of 3, A: " in said
    assert "FAKE" not in said


@pytest.mark.parametrize("table, variables, says", [
    ({"Klant": ["A"], "Total": [1]}, "",
     "No column has the name of a variable.*The columns are Klant, Total. The "
     "variables are customer, region.*customer = {Klant}"),
    ({"Customer": ["A"]}, "", "customer = {Customer}"),
    ({"customer": ["A"], "REGION": ["B"]}, "", "region = {REGION}"),
    ({"customer": ["A"]}, "client = {customer}",
     "has no variable client. It has customer, region"),
    ({"customer": ["A"]}, "region = {Customre}", "Customre"),
    ({"customer": ["A"]}, "customer = Acme",
     "No column has the name of a variable"),
])
def test_what_does_not_fit_is_said_before_anything_runs(flow, table, variables,
                                                        says):
    letters(flow)
    with pytest.raises((ValueError, KeyError), match=says):
        run(flow, pd.DataFrame(table), variables=variables)
    assert written(flow) == {}


def test_a_heading_on_two_columns_is_no_variable(flow):
    letters(flow)
    table = pd.DataFrame([["A", "B", 1]], columns=["customer", "customer", "n"])
    with pytest.raises(ValueError, match="Two columns are called customer"):
        run(flow, table)


def test_a_variable_that_two_steps_give(flow):
    letters(flow)
    flow.add("flograph.input.text", "Who", variable="customer", value="Cit")
    with pytest.raises(ValueError, match=(
            r"\[Settings\] and \[Who\] in flow.flograph both give the "
            r"variable customer, so no step can use it. Rename one")):
        run(flow, ["Acme"])


def test_a_flow_without_variables(flow):
    flow.text_file(path="out/a.txt")
    with pytest.raises(ValueError, match="no variable for a row to set"):
        run(flow, ["A"])


# ------------------------------------------------------------- cells as text

def test_a_cell_is_what_somebody_would_type():
    def typed(*cells, **kind):
        return flow_rows.as_typed(pd.Series(list(cells), **kind))

    assert typed(1001, None) == ["1001", ""]
    assert typed(1.5, 2.0) == ["1.5", "2"]
    assert typed(True, False) == ["True", "False"]
    assert typed(" Fjord A/S ", None, "") == ["Fjord A/S", "", ""]
    assert typed(pd.Timestamp("2026-03-04"), pd.NaT,
                 pd.Timestamp("2026-03-04 14:30")) == [
        "2026-03-04", "", "2026-03-04 14:30"]
    assert typed(datetime.date(2026, 3, 4), 7.0, "03/04/2026") == [
        "2026-03-04", "7", "03/04/2026"]
    assert typed("a", "b", dtype="category") == ["a", "b"]


def test_a_cell_with_a_line_break_fails_that_row_alone(flow):
    letters(flow)
    came, ctx = run(flow, ["Acme", "Two\nlines", "Beta"])
    assert list(came["status"]) == ["done", "failed", "done"]
    assert "line break" in came["message"][1] and came["report"][1] == ""
    assert sorted(written(flow)) == ["Acme", "Beta"]
    [line] = ctx.losses
    assert line.startswith("1 of 3 rows failed") and line.endswith(
        ", such as 'Two lines'")


def test_a_row_with_a_blank_in_a_column_that_is_used_is_not_run(flow):
    """A filter keeps everybody's rows for a blank."""
    flow.variables("customer = Nobody\ntitle = None\nregion = North")
    flow.text_file(text="${customer}, ${title}", path="out/${customer}.txt")
    came, ctx = run(flow, pd.DataFrame({
        "customer": ["Acme", None, "Beta", "  ", "Cit"],
        "No": [1, 2, None, None, 5], "Name": ["a", "b", "c", "", None],
        "note": ["", "ask", "", "", ""]}),
        variables="title = {No} {Name}\nregion =")
    assert written(flow) == {"Acme.txt": "Acme, 1 a"}
    assert list(came["status"]) == ["done", *["not run"] * 4]
    assert list(came["message"]) == [
        "", "It has nothing in customer.", "It has nothing in No.",
        "It has nothing in No, Name and customer.", "It has nothing in Name."]
    # an empty line is none of anybody's business; one with a note is
    assert ctx.losses == [
        "3 of 5 rows were not run, because a filter takes a blank for "
        "everybody. Fill in the blanks first, such as with Missing Values. "
        "They are in customer, No and Name, such as 'row 2', 'row 3', 'row 5'"]


def test_nothing_in_any_row(flow):
    letters(flow)
    with pytest.raises(RuntimeError, match="No row could be run. row 1: It has "
                                           "nothing in customer"):
        run(flow, ["", None])


def test_a_table_without_rows(flow):
    """The source was empty that day. Nobody has a report, and it says so."""
    letters(flow)
    came, ctx = run(flow, pd.DataFrame({"customer": []}))
    assert list(came.columns) == ["customer", "report", "status", "message",
                                  "seconds"]
    assert len(came) == 0 and written(flow) == {}
    assert ctx.losses == [f"The table {runlog.NO_ROWS}"]


def test_rows_that_ask_for_the_same_are_run_once(flow):
    letters(flow)
    book = flow.folder / "book"
    flow.step("Counts", script=COUNTS, text="${customer}", book=str(book))
    came, ctx = run(flow, pd.DataFrame({
        "customer": ["Acme", "Beta", "Acme"], "contact": ["Ann", "Bo", "Cy"]}))
    assert book.read_text().split() == ["'Acme'", "'Beta'"]
    assert came["report"][0] == came["report"][2] != came["report"][1]
    assert list(came["contact"]) == ["Ann", "Bo", "Cy"]
    assert any("the same for row 3" in line for line in ctx.logs)


def test_what_makes_no_difference_to_a_control_is_no_other_row(flow):
    """5 and 5.0 are one value of a slider, and nothing runs for the second."""
    flow.add("flograph.input.slider", "Top", variable="top", value=3)
    flow.text_file(text="${top}", path="out/${top}.txt")
    came, _ctx = run(flow, pd.DataFrame({"top": ["5", "5.0", "6"]}))
    assert list(came["status"]) == ["done"] * 3
    assert came["report"][0] == came["report"][1]
    came, _ctx = run(flow, pd.DataFrame({"top": ["5", "abc", "5.0"]}))
    assert list(came["status"]) == ["done", "failed", "done"]
    assert came["report"][0] == came["report"][2]


@pytest.mark.parametrize("child, parent, cell, stops", [
    ("month", "day", "03/04/2026", True), ("month", "day", "13/04/2026", False),
    ("day", "day", "03/04/2026", False), ("", "day", "03/04/2026", False),
    ("month", "day", pd.Timestamp("2026-04-03"), False),
])
def test_a_date_that_the_child_reads_the_other_way(flow, child, parent, cell,
                                                   stops):
    flow.variables("day = 2026-01-01")
    flow.text_file(text="${day}", path="out/x${day}.txt")
    flow.graph.set_date_order(child)
    dates.listen(parent, set())
    try:
        if not stops:
            assert list(run(flow, pd.DataFrame({"day": [cell]}))[0]["status"]
                        ) == ["done"]
            return
        with pytest.raises(dates.DateOrderError, match="another day") as error:
            run(flow, pd.DataFrame({"day": [cell]}))
    finally:
        dates.listen(None, None)
    assert written(flow) == {}
    fix = error.value.fix
    assert fix["port"] == "table" and fix["params"]["columns"] == "day"
    assert fix["type_id"] == "flograph.transform.convert_types"


# -------------------------------------------------------------- file names

def test_a_table_in_a_database_is_a_place_as_well(flow):
    flow.variables("customer = Nobody\nyear = 2025")
    sales = flow.table([("customer", "text")], [["Acme"], ["Bo"], ["Cit"]])
    one = flow.add("flograph.transform.filter_rows", "One", sales,
                   column="customer", match="equals", value="${customer}")
    base = "sqlite:///" + (flow.folder / "sales.db").as_posix()
    to = flow.add("flograph.connect.sql_write", "To database", one, url=base,
                  table="report", if_exists="replace")
    with pytest.raises(ValueError, match=(
            r"\[To database\] would write the same table for every row: .* is "
            r"report. Put \$\{customer\} in it")):
        run(flow, ["Acme", "Cit"])

    to.params["table"] = "report ${year}"
    came, _ctx = run(flow, pd.DataFrame({"customer": ["Acme", "Cit", "Bo"],
                                         "year": [2025, 2025, 2026]}))
    assert list(came["status"]) == ["done", "failed", "done"]
    assert ("it would save over report 2025, the table of row 1 (Acme)"
            in came["message"][1])

    to.params.update(table="report", if_exists="append")
    assert list(run(flow, ["Acme", "Cit"])[0]["status"]) == ["done"] * 2


def test_two_rows_never_write_one_file(flow):
    letters(flow)
    came, ctx = run(flow, ["A/S", "A\\S", "B"])
    assert list(came["status"]) == ["done", "failed", "done"]
    assert "the file of row 1 (A/S)" in came["message"][1]
    assert written(flow) == {"A-S": "Dear A/S", "B": "Dear B"}


def test_a_folder_typed_before_a_cell_is_one_and_the_cell_a_name(flow):
    """*Beta: West* was an empty file Beta, and its row said done."""
    flow.variables("out = nowhere\nwho = Nobody\nday = 1")
    flow.text_file(text="Dear ${who}, ${day}", path="${out}.txt")
    names = ["Beta: West", "Beta: East", "Fjord A/S", "..", "Acme"]
    came, _ctx = run(flow, pd.DataFrame({"Customer": names}), variables=(
        f"out = {flow.folder.as_posix()}/out/{{Customer}}\nwho={{Customer}}\n"
        f"day = on {{Customer}}"))
    assert list(came["status"]) == ["done"] * 5, list(came["message"])
    colon = "-" if sys.platform == "win32" else ":"
    assert written(flow) == {
        f"{name}.txt": f"Dear {who}, on {who}" for name, who in zip(
            [f"Beta{colon} West", f"Beta{colon} East", "Fjord A-S", "--",
             "Acme"], names)}


def test_a_cell_after_a_folder_that_is_a_cell_is_a_name_too(flow):
    flow.variables("out = nowhere\nwho = Nobody")
    flow.text_file(text="Dear ${who}", path="${out}.txt")
    folder = f"{flow.folder.as_posix()}/out"
    names = ["Beta: West", "Fjord A/S", "Acme"]
    came, _ctx = run(flow, pd.DataFrame({"Customer": names, "Folder": folder}),
                     variables="out = {Folder}/{Customer}\nwho = {Customer}")
    assert list(came["status"]) == ["done"] * 3, list(came["message"])
    colon = "-" if sys.platform == "win32" else ":"
    assert written(flow) == {
        f"Beta{colon} West.txt": "Dear Beta: West",
        "Fjord A-S.txt": "Dear Fjord A/S", "Acme.txt": "Dear Acme"}


@pytest.mark.parametrize("regions", ["NSNS", "NNSS"])
def test_rows_that_want_the_same_of_a_file_may_share_it(flow, regions):
    """In whatever order they are: a row was refused the file of its region if
    one of another region came in between."""
    letter = letters(flow)
    flow.text_file("Region", "Of ${region}", "out/of ${region}")
    came, _ctx = run(flow, pd.DataFrame({"customer": list("ABCD"),
                                         "region": list(regions)}))
    assert list(came["status"]) == ["done"] * 4, list(came["message"])
    assert written(flow) == {"of N": "Of N", "of S": "Of S",
                             **{name: f"Dear {name}" for name in "ABCD"}}
    assert [{Path(path).name for path in paths.split("; ")}
            for paths in came["report"]] == [
        {name, f"of {region}"} for name, region in zip("ABCD", regions)]
    # another's is another's all the same
    flow.graph.set_param(letter.id, "path", "out/of ${region}")
    came, _ctx = run(flow, pd.DataFrame({"customer": list("ABC"),
                                         "region": list("NNS")}))
    assert list(came["status"]) == ["done", "failed", "done"]
    assert "the file of row 1 (A)" in came["message"][1]


def test_a_row_that_changes_nothing_has_its_report(flow):
    """Two contacts at one customer. Only the first of them had it."""
    letters(flow)
    flow.variables("contact = Nobody", "More")
    flow.step("Ask", text="${contact}")
    came, _ctx = run(flow, pd.DataFrame({
        "customer": ["Acme", "Acme", "Beta", "Beta"],
        "contact": ["Ann", "Bo", "Bo", "Cy"]}))
    assert list(came["status"]) == ["done"] * 4
    assert [Path(path).name for path in came["report"]] == [
        "Acme", "Acme", "Beta", "Beta"]


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"),
                    reason="there they are two files")
def test_capitals_alone_make_no_file_of_their_own(flow):
    letters(flow)
    came, _ctx = run(flow, ["Acme", "ACME", "B"])
    assert list(came["status"]) == ["done", "failed", "done"]
    assert "the file of row 1 (Acme)" in came["message"][1]


def test_the_same_file_for_every_row_is_refused(flow):
    letters(flow, path="out/letter.txt")
    with pytest.raises(ValueError, match=r"\[Letter\] would write the same "
                                         r"file.*Put \$\{customer\} in it"):
        run(flow, ["A", "B"])
    assert written(flow) == {}
    assert list(run(flow, ["A"])[0]["status"]) == ["done"]  # one is no crowd


def test_one_that_adds_to_its_file_may_have_the_same(flow):
    letters(flow, path="out/letter.txt", text="${customer};", mode="append")
    run(flow, ["A", "B"])
    assert written(flow) == {"letter.txt": "A;B;"}


@pytest.mark.parametrize("setting, value, name", [
    ("${c}.pdf", "Fjord A/S", "Fjord A-S.pdf"),
    ("${c}/r.pdf", "../x", "..-x/r.pdf"),
    ("${c}/r.pdf", "C:/Reports", "C:/Reports/r.pdf"),
    ("${c}/r.pdf", r"\\server\reports", r"\\server\reports/r.pdf"),
    ("${c}/r.pdf", "/home/anna", "/home/anna/r.pdf"),
])
def test_a_cell_at_the_start_is_a_name_too(registry, setting, value, name):
    node = registry.instantiate("flograph.io.save_report")
    node.params["path"] = setting
    assert substitute_params(node, {"c": value}, {}, {"c"})["path"] == name


def test_a_date_in_a_cell_is_no_placeholder(registry):
    node = registry.instantiate("flograph.io.save_report")
    node.params["path"] = "${c} {date}"
    path = substitute_params(node, {"c": "{date} {x}"}, {}, {"c"})["path"]
    now = datetime.datetime(2026, 12, 26)
    assert report_export.expand_name(path, "", now) == "{date} {x} 2026-12-26"
    # but it is for somebody who typed it in a Variables step
    path = substitute_params(node, {"c": "{date}"}, {})["path"]
    assert report_export.expand_name(path, "", now) == "2026-12-26 2026-12-26"
    node = registry.instantiate("flograph.io.write_text")
    node.params["path"] = "x ${c}"
    assert substitute_params(node, {"c": "{date}"}, {}, {"c"})["path"] \
        == "x {date}"


# -------------------------------------------------- what would go unnoticed

def test_a_frozen_step_in_between(flow):
    flow.variables("customer = Nobody")
    above = flow.step("Totals", text="for ${customer}")
    flow.graph.set_frozen(above.id, True)
    flow.add("flograph.io.write_text", "Letter", above, path="out/${customer}")
    with pytest.raises(ValueError, match=r"\[Totals\] is frozen, so"):
        run(flow, ["A", "B"])
    assert written(flow) == {}


@pytest.mark.parametrize("alone", [False, True])
@pytest.mark.parametrize("how", ["is frozen", "runs only when asked"])
def test_a_saver_that_is_kept_back_is_left_out(flow, qtbot, how, alone):
    """It was put out of the way, and nothing comes after it."""
    letter = letters(flow)
    text = flow.graph.input_connection(letter.id, "text").src_node
    archive = flow.add("flograph.io.write_text", "Archive",
                       flow.graph.nodes[text], path="out/old ${customer}")
    if alone:
        flow.graph.remove_node(letter.id)

    def later(graph):
        if how == "is frozen":
            graph.set_frozen(archive.id, True)
        else:
            graph.set_manual(archive.id, True)
    results_of(flow, qtbot, later)
    for made in (flow.folder / "out").iterdir():
        made.unlink()
    if alone:
        with pytest.raises(ValueError, match=(
                rf"Nothing would be made: \[Archive\] {how}\.")):
            run(flow, ["A", "B"], save=False)
        return
    came, ctx = run(flow, ["A", "B"], save=False)
    assert list(came["status"]) == ["done"] * 2
    assert written(flow) == {"A": "Dear A", "B": "Dear B"}
    assert [Path(path).name for path in came["report"]] == ["A", "B"]
    assert any(f"[Archive] {how}, so its saved result is used" in line
               for line in ctx.logs)


def test_the_log_says_which_saved_results_are_used(flow, qtbot):
    flow.variables("customer = Nobody")
    book = flow.folder / "book"
    rates = flow.step("Rates", script=COUNTS, text="old", book=str(book))
    letter = flow.step("Letter", rates, customer="${customer}", script=ODD_ONE
                       .replace("DO", "import os; os._exit(9)")
                       .replace('"to " ', 'value + " to " '))
    flow.add("flograph.io.write_text", "Write", letter,
             path="out/${customer}")

    def later(graph):
        graph.set_frozen(rates.id, True)
        graph.set_param(rates.id, "text", "new")
    results_of(flow, qtbot, later)
    _came, ctx = run(flow, ["A", "Odd", "B"], save=False)   # two processes
    assert written(flow)["B"] == "old to B"
    [line] = [line for line in ctx.logs if "saved result" in line]
    assert line.startswith(
        "In flow.flograph: [Rates] is frozen, so its saved result is used "
        "although its settings, or something above it, have changed since. "
        "It is from ")


def test_nothing_that_goes_by_the_variable(flow):
    flow.variables("customer = Nobody")
    flow.text_file(text="hello", path="out/a.txt")
    with pytest.raises(ValueError, match="Nothing that .* goes by customer"):
        run(flow, ["A", "B"])


SALES = [["Acme", "North", 111], ["Beta", "South", 222], ["Cit", "North", 333]]


def statement(flow, value="${customer}", variables="customer = Nobody",
              column="customer", match="equals", form="HTML"):
    """A page with one customer's rows, that has his name as its name."""
    flow.variables(variables)
    read = flow.table([("customer", "text"), ("region", "text"),
                       ("amount", "number")], SALES, "Read sales")
    one = flow.add("flograph.transform.filter_rows", "One customer", read,
                   column=column, match=match, value=value)
    months = flow.add("flograph.viz.show_table", "Months", one)
    flow.report(flow.page("# Statement\n\n![[Months]]", "Statement"), form,
                path="out/${customer}")
    return read, one, months


@pytest.mark.parametrize("names", [["Acme", "Beta"], ["Acme"]])
@pytest.mark.parametrize("how", ["typed", "beside", "order", "bypassed",
                                 "off", "text", "region"])
def test_only_the_name_of_the_file_is_the_rows(flow, how, names):
    """Each customer's report would have the figures of all of them."""
    says = (r"Only the name of what \[Save HTML\] makes goes by customer, so "
            r"every row would give the same. Write \$\{customer\}")
    if how == "typed":
        statement(flow, value="Acme")
    elif how == "beside":           # from before the filter
        read, _one, months = statement(flow)
        flow.graph.connect(read.id, "table", months.id, "table")
    elif how == "order":            # a wire that only says what comes first
        read, one, months = statement(flow)
        flow.graph.connect(read.id, "table", months.id, "table")
        flow.graph.connect(one.id, "flow", months.id, "flow")
    elif how == "bypassed":
        _read, one, _months = statement(flow)
        flow.graph.set_bypassed(one.id, True)
        says = r"\[One customer\] is bypassed, so \$\{customer\} in it"
    elif how == "off":              # and the page shows a table without it
        read, one, months = statement(flow)
        flow.graph.connect(read.id, "table", months.id, "table")
        flow.graph.set_active(one.id, False)
    elif how == "text":
        statement(flow, form="Markdown")
        says = r"\[Save Markdown\] saves the text of its page as it is written"
    else:                           # another variable of the same step
        statement(flow, "${region}", "customer = Nobody\nregion = North",
                  "region")
    with pytest.raises(ValueError, match=says):
        run(flow, names)
    assert written(flow) == {}


def test_two_customers_would_get_the_same_report(flow):
    """The filter goes by the region alone, and two of them share one."""
    statement(flow, "${region}", "customer = Nobody\nregion = North", "region")
    with pytest.raises(ValueError, match=(
            r"Only the name of what \[Save HTML\] makes goes by customer, so "
            r"row 1 \(Acme\) and row 3 \(Cit\) would give the same")):
        run(flow, pd.DataFrame(SALES, columns=["customer", "region", "n"]))
    assert written(flow) == {}


@pytest.mark.parametrize("wired", [True, False])
def test_everybodys_figures_are_not_sent_to_each(flow, wired):
    flow.variables("to = a@example.com")
    sales = flow.table([("customer", "text"), ("amount", "number")],
                       [["Acme", 111], ["Beta", 222]])
    flow.add("flograph.automation.notify", "Mail", sales if wired else None,
             "data", channel="email", email_to="${to}", message="It is ready",
             smtp_host="localhost.invalid", on_error="warn")
    table = pd.DataFrame({"to": ["a@example.com", "b@example.com"]})
    if wired:
        with pytest.raises(ValueError, match=r"Only the address .*\[Mail\]"):
            run(flow, table)
    else:       # the same few words to everybody are a mail like any other
        assert list(run(flow, table)[0]["status"]) == ["done"] * 2


def test_what_may_look_like_only_the_name(flow):
    """A step in the middle that is bypassed, but only had the name of a file
    in it; and code of the user's own, which has all variables."""
    flow.variables("customer = Nobody")
    sales = flow.table([("customer", "text"), ("amount", "text")],
                       [["Acme", 111], ["Beta", 222]])
    one = flow.step("Own", sales, name="${customer}", script="""
NODE = {"label": "Own", "category": "Test", "version": "1.0",
        "inputs": [("table", "dataframe")], "outputs": [("table", "dataframe")]}
PARAMS = [{"name": "name", "type": "string", "default": ""}]
def run(ctx, table):
    return {"table": table[table["customer"] == ctx.vars["customer"]]}
""")
    copy = flow.add("flograph.io.write_csv", "Copy", one,
                    path="out/copy ${customer}.csv")
    flow.graph.set_bypassed(copy.id, True)
    flow.add("flograph.io.write_csv", "Write", copy, path="out/${customer}.csv")
    run(flow, ["Acme", "Beta"])
    assert {name: text.split()[1:] for name, text in written(flow).items()
            } == {"Acme.csv": ["Acme,111"], "Beta.csv": ["Beta,222"]}


def test_the_log_names_what_every_report_has(flow):
    if not QFontDatabase.families():
        pytest.skip("this machine has no fonts to write a report with")
    _read, one, _months = statement(flow)
    flow.add("flograph.viz.card", "Total", one, column="amount")
    flow.add("flograph.viz.show_table", "All", _read)
    flow.graph.set_page_body("statement", "![[Months]] ![[Total]] ![[All]]")
    _came, ctx = run(flow, ["Acme", "Beta"])
    assert "In flow.flograph: The same on every report: All." in ctx.logs


@pytest.mark.parametrize("wired", [False, True])
@pytest.mark.parametrize("match, names, amiss", [
    ("contains", ["Joanna", "Ann", "Bo"], {1: "row 1 (Joanna)"}),
    ("ends with", ["Joanna", "Anna"], {1: "row 1 (Joanna)"}),
    ("starts with", ["Ann", "Annika"], {0: "row 2 (Annika)"}),
    ("starts with", ["Ann", "Joanna"], {}), ("contains", ["Ann", "Bo"], {}),
    ("contains", ["*", "Bo"], {}), ("equals", ["Ann", "Annika"], {}),
    ("matches pattern (regex)", ["Joanna", "Ann"], {1: "row 1 (Joanna)"}),
    ("matches pattern (regex)", ["Ann", "St. Mary"], {}),
    # Anna is in Joanna, who isn't run herself
    ("contains", ["Joanna", "Anna", "Joanna B"],
     {0: "row 3 (Joanna B)", 1: "row 1 (Joanna)"}),
])
def test_a_name_that_is_part_of_another(flow, match, names, amiss, wired):
    who = flow.add("flograph.input.text", "Who", variable="customer")
    sales = flow.table([("customer", "text")], [[name] for name in names])
    one = flow.add("flograph.transform.filter_rows", "One customer", sales,
                   column="customer", match=match,
                   value="" if wired else "${customer}")
    if wired:
        flow.graph.connect(who.id, "value", one.id, "value")
    flow.add("flograph.io.write_csv", "Write", one, path="out/${customer}.csv")
    came, ctx = run(flow, names)
    assert list(came["status"]) == ["not run" if at in amiss else "done"
                                    for at in range(len(names))]
    for at, whose in amiss.items():
        assert came["message"][at] == (
            f"With Match set to {match}, [One customer] would get what belongs "
            f"to {whose} as well. Set it to equals. If it is meant, write "
            f"customer {'matches' if 'regex' in match else match} "
            f'"${{customer}}" under Conditions instead.')
    if len(amiss) == 1:
        assert ctx.losses == [
            f"1 of {len(names)} rows was not run, because a filter would give "
            f"it something else than its own. The column message says what to "
            f"change, such as '{names[at]}'" for at in amiss]


def test_a_name_in_a_pattern(flow):
    """Acme (UK) is a pattern for Acme UK: her report was empty, and done."""
    flow.variables("customer = Nobody")
    names = ["Ann", "Annika", "Acme (UK)"]
    sales = flow.table([("customer", "text")], [[name] for name in names])
    one = flow.add("flograph.transform.filter_rows", "One customer", sales,
                   column="customer", match="matches pattern (regex)",
                   value="^${customer}$")
    flow.add("flograph.io.write_csv", "Write", one, path="out/${customer}.csv")
    came, _ctx = run(flow, names)
    assert list(came["status"]) == ["done", "done", "not run"]
    assert came["message"][2] == (
        "With Match set to matches pattern (regex), [One customer] reads this "
        "cell as a pattern, and that doesn't find the name itself. Set it to "
        "equals, with only ${customer} as its Value. If the cell is meant as a "
        'pattern, write customer matches "^${customer}$" under Conditions '
        "instead.")
    assert {name: text.split()[1:] for name, text in written(flow).items()
            } == {"Ann.csv": ["Ann"], "Annika.csv": ["Annika"]}
    # what it says to do has to work
    flow.graph.set_param(one.id, "match", "equals")
    flow.graph.set_param(one.id, "value", "${customer}")
    came, _ctx = run(flow, names)
    assert list(came["status"]) == ["done"] * 3
    assert {text.split("\n", 1)[1].strip().strip('"')
            for text in written(flow).values()} == set(names)


def test_a_pattern_that_is_meant(flow):
    """What the message says to do has to work: a table of patterns."""
    flow.variables("area = Nobody\npostcode = x")
    sales = flow.table([("customer", "text")], [["N1 2AB"], ["E1 6AN"]])
    one = flow.add("flograph.transform.filter_rows", "Its area", sales,
                   column="customer", match="matches pattern (regex)",
                   value="${postcode}")
    flow.add("flograph.io.write_csv", "Write", one, path="out/${area}.csv")
    table = pd.DataFrame({"area": ["North", "East"],
                          "postcode": [r"^N\d", r"^E\d"]})
    with pytest.raises(RuntimeError, match="could be run") as said:
        run(flow, table)
    advice = str(said.value).split(", write ")[1].split(" under Conditions")[0]
    flow.graph.set_param(one.id, "value", "")
    flow.graph.set_param(one.id, "conditions", advice)
    came, _ctx = run(flow, table)
    assert list(came["status"]) == ["done", "done"]
    assert {name: text.split()[1] for name, text in written(flow).items()
            } == {"North.csv": "N1", "East.csv": "E1"}


def test_a_pattern_for_a_name_from_two_columns(flow):
    flow.variables("customer = Nobody")
    filtered(flow, ["Ann Lee", "Ann Leeson"], value="${customer}",
             match="matches pattern (regex)")
    came, _ctx = run(flow, pd.DataFrame({
        "First": ["Ann", "Ann"], "Last": ["Lee", "Leeson"]}),
        variables="customer = {First} {Last}")
    assert list(came["status"]) == ["not run", "done"]


@pytest.mark.parametrize("value", [
    r"^${First}\s+${Last}$", "^${First}[-_ ]${Last}$", "^${First}.${Last}$"])
def test_a_pattern_between_two_names(flow, value):
    """It doesn't find itself, and is right all the same."""
    flow.variables("First = x\nLast = y")
    sales = flow.table([("customer", "text")],
                       [["Ann Lee"], ["Ann  Bo"], ["Joanna Lee"]])
    flow.add("flograph.io.write_csv", "Write", flow.add(
        "flograph.transform.filter_rows", "One customer", sales,
        column="customer", match="matches pattern (regex)", value=value),
        path="out/${First} ${Last}.csv")
    came, _ctx = run(flow, pd.DataFrame({
        "First": ["Ann", "Joanna"], "Last": ["Lee", "Lee"]}))
    assert list(came["status"]) == ["done", "done"]
    assert {name: text.split("\n")[1:-1] for name, text in written(flow).items()
            } == {"Ann Lee.csv": ["Ann Lee"], "Joanna Lee.csv": ["Joanna Lee"]}


@pytest.mark.parametrize("value, variables, rows, says", [
    (r"^${First}\s+${Last}", "", [("Ann", "Lee"), ("Ann", "Leeson")],
     "belongs to row 2 (Ann) as well"),
    (r"${First} \d* ?${Last}", "", [("Ann", "Lee"), ("Ann", "Leeson")],
     "belongs to row 2 (Ann) as well"),
    (r"^${First}\s+${Last}$", "", [("Bo (UK)", "Lee"), ("Ann", "Lee")],
     "doesn't find the name itself"),
    ("^${First}.*${Last}$", "", [("Ann", "Lee"), ("Ann Marie", "Lee")],
     "belongs to row 2 (Ann Marie) as well"),
    ("^${First}, *${Last}", "", [("Ann", "Lee"), ("Ann", "Leeson")],
     "belongs to row 2 (Ann) as well"),
    ("^${customer}$", "customer = {First} + {Last}",
     [("Ann", "Lee"), ("Ann", "Bo")], "doesn't find the name itself"),
    ("${customer}", "customer = {First} ({Last})",
     [("Ann", "Lee"), ("Ann", "Bo")], "doesn't find the name itself"),
])
def test_a_pattern_that_finds_another_or_nothing(flow, value, variables, rows,
                                                 says):
    """What stands between two cells is a pattern, or was not meant as one."""
    flow.variables("First = x\nLast = y\ncustomer = z")
    sales = flow.table([("customer", "text")], [
        ["Ann Lee"], ["Ann Leeson"], ["Bo (UK) Lee"], ["Ann + Lee"]])
    flow.add("flograph.io.write_csv", "Write", flow.add(
        "flograph.transform.filter_rows", "One customer", sales,
        column="customer", match="matches pattern (regex)", value=value),
        path="out/${First} ${Last} ${customer}.csv")
    flow.step("Other", text="${First}")
    try:
        came, _ctx = run(flow, pd.DataFrame(rows, columns=["First", "Last"]),
                         variables=variables)
    except RuntimeError as exc:         # no row at all is run
        assert says in str(exc)
        return
    assert came["status"][0] == "not run" and says in came["message"][0]
    if variables:
        return
    between = ", " if "," in value else " "
    assert (f"Set it to equals, with only ${{First}}{between}${{Last}} as its "
            f"Value.") in came["message"][0]


def test_a_pattern_that_is_typed_in_run_flow(flow):
    flow.variables("customer = Nobody\npattern = none")
    flow.add("flograph.io.write_csv", "Write", flow.add(
        "flograph.transform.filter_rows", "One customer",
        flow.table([("customer", "text")], [["Ann"], ["Joanna"]]),
        column="customer", match="matches pattern (regex)",
        value="${pattern}"), path="out/${customer}.csv")
    came, _ctx = run(flow, ["Ann", "Joanna"],
                     variables="pattern = ^{customer}$")
    assert list(came["status"]) == ["done", "done"]
    assert {name: text.split("\n")[1:-1] for name, text in
            written(flow).items()} == {
                "Ann.csv": ["Ann"], "Joanna.csv": ["Joanna"]}


def test_a_cell_with_a_login_in_it_is_no_name(flow):
    """No heading says so, and it comes before the customer."""
    flow.variables("db = none\ncustomer = Nobody")
    flow.add("flograph.io.write_text", "Letter", flow.add(
        "flograph.input.text", "Dear", value="${db}"), path="out/${customer}")
    came, ctx = run(flow, pd.DataFrame({
        "Database": [f"sales://accounts_reporting:FAKE-{each}@db.example/x"
                     for each in ("Kettle-73q", "Horse-41z")],
        "customer": ["Ann", "Bo"]}), variables="db = {Database}")
    assert list(came["status"]) == ["done", "done"]
    said = "\n".join([*ctx.logs, *ctx.losses, *came["message"]])
    assert "1 of 2, Ann: " in said and "FAKE" not in said


def test_a_space_behind_a_name_is_said(flow):
    """It is not in the name of a report, and a filter that looks for the name
    doesn't find those that have it."""
    flow.variables("customer = Nobody")
    filtered(flow, ["Acme ", "Beta"], value="${customer}", match="equals")
    came, ctx = run(flow, pd.DataFrame({
        "customer": ["Acme ", "Beta"], "Town": [" Bath", "York"]}))
    assert list(came["status"]) == ["done", "done"]
    assert ctx.losses == [
        "1 of 2 cells in customer has a space at the beginning or the end, "
        "which is not used. If it is in the data of flow.flograph as well, a "
        "filter set to equals doesn't find it there. Take it away in both, "
        "with String Manipulation set to strip, such as in row 1"]


@pytest.mark.parametrize("over", ["reroute", "goto", "bypassed", "constant"])
def test_a_control_that_is_wired_in_a_roundabout_way(flow, over):
    who = flow.add("flograph.input.text", "Who", variable="customer")
    if over == "reroute":
        last = flow.add("flograph.util.reroute", "Bend", flow.add(
            "flograph.util.reroute", "Bend", who))
    elif over == "goto":
        last = flow.add("flograph.util.goto_from", "From", source=flow.add(
            "flograph.util.goto", "Goto", who).id)
    elif over == "bypassed":
        last = flow.step("Upper case", who)
        flow.graph.set_bypassed(last.id, True)
    else:
        last = flow.add("flograph.util.constant", "Name", value="${customer}")
    one = filtered(flow, ["Ann", "Joanna"], match="contains")
    flow.graph.connect(last.id, last.spec.outputs[0].name, one.id, "value")
    came, _ctx = run(flow, ["Ann", "Joanna"])
    assert list(came["status"]) == ["not run", "done"]
    assert "what belongs to row 2 (Joanna) as well" in came["message"][0]


def filtered(flow, names, kind="flograph.transform.filter_rows", **params):
    """A file with what one customer has of a table that has them all."""
    sales = flow.table([("customer", "text")], [[name] for name in names])
    one = flow.add(kind, "One customer", sales, column="customer", **params)
    flow.add("flograph.io.write_csv", "Write", one, path="out/${customer}.csv")
    return one


def own(flow, names):
    """Whether each customer's file has his rows, and nobody else's."""
    files = {name: pd.read_csv(flow.folder / "out" / f"{name}.csv")
             for name in names}
    return all(list(file["customer"]) == [name]
               for name, file in files.items())


@pytest.mark.parametrize("control", [True, False])
def test_a_comma_in_a_name_is_no_list_of_names(flow, control):
    """Acme gets nothing here, and so he need not be in the table."""
    if control:
        flow.add("flograph.input.text", "Who", variable="customer")
    else:
        flow.variables("customer = Nobody")
    one = filtered(flow, ["Acme", "Acme, Inc.", "Beta"], match="is one of",
                   value="${customer}")
    came, _ctx = run(flow, ["Acme, Inc.", "Beta"])
    assert list(came["status"]) == ["not run", "done"]
    assert came["message"][0] == (
        "With Match set to is one of, [One customer] takes a comma for the end "
        "of a name. Set it to equals. If several names are meant, put each on "
        "a line of its own in the cell." + (
            "" if control else " For that the variable has to come from a Text "
                               "control, not from a Variables step."))
    if control:         # and so it is
        save_to = next(node for node in flow.graph.nodes.values()
                       if node.label == "Write")
        flow.graph.set_param(save_to.id, "path", "out/both.csv")
        came, _ctx = run(flow, ["Acme\nBeta"])
        assert list(came["status"]) == ["done"]
        flow.graph.set_param(save_to.id, "path", "out/${customer}.csv")
        [made] = came["report"]
        assert list(pd.read_csv(made)["customer"]) == ["Acme", "Beta"]
    one.params["match"] = "equals"
    assert list(run(flow, ["Acme, Inc.", "Beta"])[0]["status"]) == ["done"] * 2
    assert own(flow, ["Acme, Inc.", "Beta"])


def test_a_list_that_is_typed_is_meant(flow):
    """The commas are in the line in Variables, and not in a cell."""
    flow.variables("customer = Nobody\nboth = None")
    filtered(flow, ["Acme", "Beta", "Cit"], match="is one of", value="${both}")
    table = pd.DataFrame({"customer": ["Acme", "Cit, Inc."],
                          "partner": ["Beta", "Dot"]})
    came, _ctx = run(flow, table, variables="both = {customer}, {partner}")
    assert list(came["status"]) == ["done", "not run"]
    assert written(flow)["Acme.csv"].split() == ["customer", "Acme", "Beta"]


def test_a_slicer_takes_a_name_apart_too(flow):
    flow.variables("customer = Nobody")
    names = ["Acme", "Acme, Inc.", "R&D > Labs", "1.10", "Beta"]
    pick = filtered(flow, [*names, "R&D", "1.1"], "flograph.viz.slicer",
                    selected="${customer}")
    table = pd.DataFrame({"customer": names, "id": range(5)})
    save_to = next(node for node in flow.graph.nodes.values()
                   if node.label == "Write")
    flow.graph.set_param(save_to.id, "path", "out/${id}.csv")
    flow.variables("id = 0", "Number")
    came, _ctx = run(flow, table)
    assert list(came["status"]) == ["done", *["not run"] * 3, "done"]
    assert set(came["message"][1:4]) == {
        "[One customer] would not take this cell for one name in Selected "
        'values. Write ["${customer}"] there. If several names are meant, '
        'write the cell as ["Acme", "Beta"].'}
    flow.graph.set_param(pick.id, "selected", '["${customer}"]')
    came, _ctx = run(flow, table)
    assert list(came["status"]) == ["done"] * 5
    assert [text.replace('"', "").splitlines()[1:]
            for text in written(flow).values()] == [[name] for name in names]
    # and so they are, as the card itself writes them
    flow.graph.set_param(pick.id, "selected", "${customer}")
    came, _ctx = run(flow, pd.DataFrame({
        "customer": ['["Acme", "Beta"]', '["Acme, Inc."]'], "id": [7, 8]}))
    assert list(came["status"]) == ["done"] * 2
    assert written(flow)["7.csv"].split() == ["customer", "Acme", "Beta"]
    assert written(flow)["8.csv"].split("\n")[1:2] == ['"Acme, Inc."']


def test_a_slicer_with_two_columns_takes_a_path(flow):
    """There a cell such as this is meant to be two names."""
    flow.variables("customer = Nobody")
    sales = flow.table([("region", "text"), ("shop", "text")],
                       [["North", "A"], ["North", "B"], ["South", "A"]])
    pick = flow.add("flograph.viz.slicer", "Shop", sales,
                    column="region, shop", selected="${customer}")
    flow.add("flograph.scripting.flow_output", "Out", pick, name="result")
    came, _ctx = run(flow, ["North > B", "North, South"])
    assert list(came["status"]) == ["done", "not run"]
    assert came["value"][0].values.tolist() == [["North", "B"]]
    # not ["${customer}"], for that would take the first one's path apart
    assert "Use Column, Match and Value" in came["message"][1]


ODD_NAMES = ["Smith", "Smith or Jones", "Marks and Spencer", "Half is empty",
             "Tom's", '"Bo"']


@pytest.mark.parametrize("line, amiss, better", [
    ("customer = ${customer}", [1, 2, 3, 5], 'customer = "${customer}"'),
    ("customer = ${customer} and customer != x", [1, 2, 3, 4, 5],
     'customer = "${customer}" and customer != x'),
    ('customer = "${customer}"', [], ""),
    ("customer = Smith", [], ""),
])
def test_a_name_with_or_in_it_is_no_condition(flow, line, amiss, better):
    flow.variables("customer = Nobody\nid = 0")
    sales = flow.table([("customer", "text")],
                       [[name] for name in [*ODD_NAMES, "Jones", "Marks"]])
    one = flow.add("flograph.transform.filter_rows", "One customer", sales,
                   conditions="# one of them\n" + line)
    flow.add("flograph.io.write_text", "Letter", flow.add(
        "flograph.input.text", "Dear", value="${customer}"),
        path="out/${id}.txt")
    flow.add("flograph.scripting.flow_output", "Out", one, name="result")
    came, _ctx = run(flow, pd.DataFrame({"customer": ODD_NAMES,
                                         "id": range(6)}))
    assert list(came["status"]) == ["not run" if at in amiss else "done"
                                    for at in range(6)]
    for at in amiss:
        assert came["message"][at] == (
            f"[One customer] would not take this cell for one name in {line}. "
            f"Write {better} there.")
    if "$" in line:
        for name, status, found in zip(ODD_NAMES, came["status"],
                                       came["value"]):
            assert status == "not run" or list(found["customer"]) == [name]


def test_a_rule_for_a_new_column_is_a_condition_too(flow):
    flow.variables("customer = Nobody")
    sales = flow.table([("customer", "text")], [["Smith"], ["Jones"]])
    rules = flow.add("flograph.transform.conditional_column", "Whose", sales,
                     rules="customer = ${customer} => his\n=> ${customer}")
    flow.add("flograph.scripting.flow_output", "Out", rules, name="result")
    came, _ctx = run(flow, ["Smith", "Smith or Jones"])
    assert list(came["status"]) == ["done", "not run"]
    assert came["message"][1].endswith(
        'Write customer = "${customer}" => his there.')


def test_conditions_that_are_in_the_table_are_meant(flow):
    """The cell is a condition, and the line in Variables is one with a cell."""
    flow.variables("customer = Nobody\nrule = x = y\nwho = x = y")
    one = filtered(flow, ["Smith", "Jones", "Smith or Jones"],
                   conditions="${rule}")
    flow.graph.set_param(one.id, "conditions", "${rule}\n${who}")
    came, _ctx = run(flow, pd.DataFrame({
        "customer": ["a", "b", "c"], "name": ["Smith", "J*", "Smith or Jones"],
        "rule": ["customer = Smith or Jones", "customer starts with J",
                 "customer contains o"]}),
        variables="who = customer = {name}")
    assert list(came["status"]) == ["done", "done", "not run"]
    assert came["message"][2] == (
        "[One customer] would not take this cell for one name in ${who}. Use "
        "Column, Match and Value of a Filter Rows for it, with Match set to "
        "equals.")
    assert written(flow)["a.csv"].split() == ["customer", "Smith"]
    assert written(flow)["b.csv"].split() == ["customer", "Jones"]


@pytest.mark.parametrize("params", [
    {"match": "equals", "value": "${customer}"},
    {"match": "is one of", "value": "${customer}"},
    {"conditions": 'customer = "${customer}"'},
])
def test_two_names_that_differ_in_capitals(flow, params):
    flow.variables("customer = Nobody\nid = 0")
    names = ["Acme", "ACME", "Beta"]
    one = filtered(flow, names, **params)
    save_to = next(node for node in flow.graph.nodes.values()
                   if node.label == "Write")
    flow.graph.set_param(save_to.id, "path", "out/${id}.csv")
    table = pd.DataFrame({"customer": names, "id": range(3)})
    came, _ctx = run(flow, table)
    assert list(came["status"]) == ["not run", "not run", "done"]
    assert came["message"][0] == (
        "[One customer] makes no difference between capitals and small "
        "letters, so it would get what belongs to row 2 (ACME) as well. If "
        "the two are one, write it the same way in both rows. If they are "
        "not, tick Match case.")
    flow.graph.set_param(one.id, "case_sensitive", True)
    came, _ctx = run(flow, table)
    assert list(came["status"]) == ["done"] * 3
    assert [text.split()[1:] for text in written(flow).values()
            ] == [[name] for name in names]


@pytest.mark.parametrize("kind", [
    ("flograph.io.read_csv_folder", "include_pattern"),
    ("flograph.io.list_files", "pattern"),
    ("flograph.io.watch_folder", "pattern")], ids=lambda kind: kind[0])
def test_the_log_says_that_file_patterns_are_not_looked_at(flow, kind):
    """Acme*.csv finds the files of Acme North as well."""
    kind, setting = kind
    flow.variables("customer = Nobody")
    (flow.folder / "in").mkdir()
    for name in ("Acme", "Acme North"):
        (flow.folder / "in" / f"{name} 1.csv").write_text("a\n1\n")
    flow.add("flograph.io.write_csv", "Write", flow.add(
        kind, "His files", **{
            "folder" if setting == "pattern" else "path": str(
                flow.folder / "in"), setting: "${customer} *.csv"}),
        path="out/${customer}.csv")
    _came, ctx = run(flow, ["Acme"])
    assert [line for line in ctx.logs if "is not looked at" in line] == [
        "In flow.flograph: [His files] picks its files by a name. Which it "
        "finds is not looked at, and Acme*.csv finds those of Acme North as "
        "well."]


def test_the_log_says_which_filters_are_not_looked_at(flow, tmp_path):
    """Those in a flow that the child runs for its part."""
    (tmp_path / "inner").mkdir()
    inner = Flow(flow.registry, tmp_path / "inner")
    inner.variables("who = Nobody")
    sales = inner.table([("customer", "text")], [["Ann"], ["Joanna"]])
    inner.add("flograph.scripting.flow_output", "Out", inner.add(
        "flograph.transform.filter_rows", "One", sales, column="customer",
        value="${who}"), name="result")
    inner.save()
    flow.variables("customer = Nobody")
    flow.add("flograph.io.write_csv", "Write", flow.add(
        RUN_FLOW, "Theirs", project=str(inner.path),
        variables="who = ${customer}"), path="out/${customer}.csv")
    flow.add(RUN_FLOW, "All", project=str(inner.path))
    _came, ctx = run(flow, ["Ann"])
    assert [line for line in ctx.logs if "flow of its own" in line] == [
        "In flow.flograph: [Theirs] runs a flow of its own for each row. The "
        "filters in it are not looked at, so set Match to equals there."]


def test_who_is_not_run_has_no_new_report(flow):
    """Last month's may still be there, and gets its note by this."""
    if not QFontDatabase.families():
        pytest.skip("this machine has no fonts to write a report with")
    statement(flow, match="contains",
              variables="customer = Nobody\nregion = North")
    reading = Reading([])
    with reading:
        came, _ctx = run(flow, pd.DataFrame({
            "customer": ["A", "A", "Acme", "Beta", None],
            "region": ["North", "South", "North", None, "South"]}))
    assert list(came["status"]) == ["not run"] * 2 + ["done"] + ["not run"] * 2
    assert reading.no_report_for == ["A, North", "A, South", "Beta"]


def test_nothing_to_make(flow):
    flow.variables("customer = Nobody")
    flow.step("Step", text="${customer}")
    with pytest.raises(ValueError, match="no Flow Output named 'result'"):
        run(flow, ["A", "B"])


def test_all_of_it_switched_off(flow):
    letter = letters(flow)
    flow.graph.set_active(letter.id, False)
    with pytest.raises(ValueError, match=r"\[Letter\] is switched off"):
        run(flow, ["A", "B"])


def test_a_table_that_comes_before_the_row(flow):
    """A wire into the Variables step wins over what is typed there."""
    values = flow.variables("customer = Nobody")
    source = flow.table([("customer", "text")], [["West"]], "Settings")
    flow.graph.connect(source.id, source.spec.outputs[0].name, values.id,
                       "table")
    flow.text_file(text="${customer}", path="out/${customer}")
    with pytest.raises(RuntimeError, match="was to be Acme, but .* gives West"):
        run(flow, ["Acme", "Beta"])
    assert written(flow) == {}


def test_a_value_that_a_slider_does_not_reach(flow):
    flow.add("flograph.input.slider", "Top", variable="top", value=3)
    flow.text_file(text="${top}", path="out/${top}.txt")
    came, _ctx = run(flow, pd.DataFrame({"top": [500, 50, None],
                                         "note": ["", "", "x"]}))
    assert list(came["status"]) == ["failed", "done", "not run"]
    assert "was to be 500" in came["message"][0]
    assert written(flow) == {"50.txt": "50"}


# ----------------------------------------------------------------- failures

def odd_one(flow, does):
    flow.variables("customer = Nobody")
    book = flow.folder / "book"
    first = flow.step("Counts", script=COUNTS, text="data", book=str(book))
    check = flow.step("Check", first, customer="${customer}",
                      script=ODD_ONE.replace("DO", does))
    flow.add("flograph.io.write_text", "Letter", check, path="out/${customer}")
    return book


def test_a_row_that_fails_does_not_stop_the_others(flow):
    book = odd_one(flow, "raise ValueError('no address for it')")
    reading = Reading([])
    with reading:
        came, ctx = run(flow, ["A", "Odd", "B"])
    assert list(came["status"]) == ["done", "failed", "done"]
    assert came["message"][1] == "[Check] no address for it"
    assert came["report"][1] == ""
    assert written(flow) == {"A": "to A", "B": "to B"}
    assert book.read_text().split() == ["'data'"]
    [line] = ctx.losses
    assert line.startswith("1 of 3 rows failed.") and "The next Run" in line
    assert line.endswith(", such as 'Odd'")
    assert sources.in_part(reading.record())
    assert sources.compare(reading.record())[0] == sources.CHANGED


def test_data_that_is_dropped_after_use_is_kept_for_the_rows(flow):
    book = odd_one(flow, "pass")
    counts = next(node for node in flow.graph.nodes.values()
                  if node.label == "Counts")
    flow.graph.set_drop_output(counts.id, True)
    run(flow, ["A", "B", "C"])
    assert book.read_text().split() == ["'data'"]


@pytest.mark.parametrize("path, region, told", [
    ("sales.csv", "NNNN", False),
    # one that all rows have, beside the one that is another each time
    ("${folder}/sales.csv", "NNNN", False), ("${region}.csv", "NNNS", False),
    # back to a file that was let go of
    ("${region}.csv", "NSNN", True),
])
def test_all_rows_are_from_one_reading(flow, path, region, told):
    """Another program saves the file anew while the rows are made, and its
    step has let go of what it had read."""
    flow.variables(f"customer = Nobody\nregion = N\nfolder = "
                   f"{flow.folder.as_posix()}")
    names, mark = ["A", "B", "C", "D"], flow.folder / "mark"

    def save(start):
        for name in ("sales.csv", "N.csv", "S.csv"):
            (flow.folder / name).write_text("customer,amount\n" + "".join(
                f"{name},{start + at}\n" for at, name in enumerate(names)))
    save(1)
    read = flow.add("flograph.io.read_csv", "Read", path=path)
    order = flow.add("flograph.transform.sort", "Sort", read, by="customer")
    one = flow.add("flograph.transform.filter_rows", "One", order,
                   column="customer", match="equals", value="${customer}")
    wait = flow.step("Wait", one, customer="${customer}", mark=str(mark),
                     script="""
NODE = {"label": "Wait", "category": "Test", "version": "1.0",
        "inputs": [("table", "dataframe")], "outputs": [("table", "dataframe")]}
PARAMS = [{"name": "customer", "type": "string", "default": ""},
          {"name": "mark", "type": "string", "default": ""}]
def run(ctx, table):
    import os, time
    while ctx.params["customer"] != "A" and not os.path.exists(
            ctx.params["mark"]):
        time.sleep(0.05)
    return {"table": table}
""")
    flow.add("flograph.io.write_csv", "Write", wait, path="out/${customer}.csv")
    for node in (read, order, one, wait):
        flow.graph.set_drop_output(node.id, True)

    class Other(FakeContext):
        def progress(self, fraction):
            if not mark.exists():       # the first row is done
                save(1000)
                mark.touch()
    _came, ctx = run(flow, pd.DataFrame({"customer": names,
                                         "region": list(region)}), Other())
    if told:
        assert ctx.losses == [
            "N.csv was saved again while the rows were done, so some are from "
            "the old one and some from the new. The next Run does all rows "
            "again"]
        return
    assert ctx.losses == []
    assert [text.split()[1] for text in written(flow).values()][:3] == [
        "A,1", "B,2", "C,3"]


def test_what_every_row_needs_is_told_once(flow):
    flow.variables("customer = Nobody")
    book = flow.folder / "book"
    first = flow.step("Counts", script=COUNTS, text="${customer}",
                      book=str(book))
    read = flow.add("flograph.io.read_csv", "Read sales",
                    path=str(flow.folder / "gone.csv"))
    flow.add("flograph.transform.filter_rows", "One", read, column="customer",
             match="equals", value="${customer}")
    flow.add("flograph.io.write_text", "Letter", first, path="out/${customer}")
    with pytest.raises(RuntimeError, match=r"\[Read sales\].*gone.csv") as error:
        run(flow, ["A", "B", "C"])
    assert "row 1" not in str(error.value)
    assert book.read_text().split() == ["'A'"]      # and the others not tried


def test_no_row_goes_well(flow):
    odd_one(flow, "raise ValueError('no address for it')")
    with pytest.raises(RuntimeError, match=r"No row went well. row 1 \(Odd\): "
                                           r"\[Check\] no address for it"):
        run(flow, ["Odd"])


def test_another_process_does_the_rest_if_one_dies(flow):
    book = odd_one(flow, "import os; os.write(1, b'its last words\\n'); "
                         "os._exit(9)")
    came, ctx = run(flow, ["A", "Odd", "B", "Odd", "C"])
    assert list(came["status"]) == ["done", "failed", "done", "failed", "done"]
    assert "ended at row 2 (Odd) with code 9" in came["message"][1]
    assert came["message"][0] == "" and "read again" in came["message"][2]
    assert sorted(written(flow)) == ["A", "B", "C"]
    assert book.read_text().split() == ["'data'", "'data'"]
    assert any("its last words" in line for line in ctx.logs)


def test_the_file_of_a_row_is_left_alone_by_the_next_process(flow):
    odd_one(flow, "import os; os._exit(9)")
    came, _ctx = run(flow, ["A/B", "Odd", "A\\B"])
    assert list(came["status"]) == ["done", "failed", "failed"]
    assert "the file of row 1 (A/B)" in came["message"][2]
    assert written(flow) == {"A-B": "to A/B"}


def test_a_password_in_the_name_of_a_file_when_a_process_dies(flow):
    """What hides it is counted from 1 again by the next process, and that was
    taken for the file of row 1."""
    flow.variables("number = 1\ncustomer = Nobody")
    flow.add("flograph.io.write_text", "Letter", flow.step(
        "Check", customer="${customer}", script=ODD_ONE.replace(
            "DO", "import os; os._exit(9)")), path="out/${number}")
    numbers = [f"55667{n}-8899" for n in range(5)]
    came, _ctx = run(flow, pd.DataFrame({
        "customer": ["A", "B", "Odd", "C", "D"], "PDF password": numbers}),
        variables="number = {PDF password}")
    assert list(came["status"]) == ["done", "done", "failed", "done", "done"]
    assert sorted(written(flow)) == numbers[:2] + numbers[3:]


def dies(flow, does="import os; os._exit(9)"):
    flow.variables("customer = Nobody")
    flow.add("flograph.io.write_text", "Letter", flow.step(
        "Check", customer="${customer}", script=ODD_ONE.replace("DO", does)),
        path="out/${customer}")


@pytest.mark.parametrize("mode", ["overwrite", "append"])
def test_what_is_made_once_for_all_when_a_process_dies(flow, mode):
    """An overview of everybody is made again by the next process. That was
    taken for the file of another row, and it ended all that were left."""
    dies(flow)
    flow.text_file("Overview", "all;", "out/overview", mode=mode)
    came, ctx = run(flow, ["A", "Odd", "B", "C"])
    assert list(came["status"]) == ["done", "failed", "done", "done"]
    assert written(flow) == {
        "A": "to A", "B": "to B", "C": "to C",
        "overview": "all;" * (1 if mode == "overwrite" else 2)}
    again = [line for line in ctx.losses if "once more" in line]
    assert again == ([] if mode == "overwrite" else [
        "In flow.flograph, [Overview] did the same thing once more at row 3 "
        "(B). What was added or sent may be there twice"])


def test_what_the_row_that_dies_has_sent_counts(flow):
    """Own code that looks as if it sends something. What only works something
    out is not named."""
    sent = flow.folder / "sent"
    dies(flow, "import os, time; "
               "[time.sleep(0.05) for _ in range(1000) "
               f"if not os.path.exists({str(sent)!r})]; "
               "time.sleep(2); os._exit(9)")
    flow.step("Send", script=f"""
NODE = {{"label": "Send", "category": "Test", "version": "1.0", "inputs": [],
        "outputs": [("out", "any")]}}
def run(ctx):
    with open({str(sent)!r}, "a") as stream:
        stream.write("sent ")
    return {{"out": 1}}
""")
    flow.step("Work", text="nothing much")
    _came, ctx = run(flow, ["Odd", "B"])
    assert sent.read_text() == "sent sent "
    [again] = [line for line in ctx.losses if "once more" in line]
    assert again.startswith("In flow.flograph, [Send] did the same")


def test_one_that_cannot_be_opened_says_why(flow):
    letters(flow)
    flow.save()
    flow.path.write_bytes(b"not a project")
    with pytest.raises(RuntimeError, match="before its first row with code 2. "
                                           "What it said last is in the Log: "
                                           ".*flow.flograph"):
        run(flow, ["A"], save=False)


@pytest.mark.parametrize("names, not_run, made", [
    (["Odd", "Odd 2", "A", "Odd 3", "Odd 4", "B"], [], ["A", "B"]),
    (["A", "Odd", "Odd 2", "Odd 3", "B"], [4], ["A"]),
])
def test_three_that_die_one_after_the_other_are_enough(flow, names, not_run,
                                                       made):
    """The table may begin with one, or have two of them side by side."""
    odd_one(flow, "import os; os._exit(9)")
    came, _ctx = run(flow, names)
    assert list(came["status"]) == [
        "failed" if name.startswith("Odd") else
        "not run" if at in not_run else "done" for at, name in enumerate(names)]
    assert sorted(written(flow)) == made
    for at in not_run:
        assert came["message"][at] == (
            "Not tried any more, because flow.flograph had to be started "
            "again at three rows one after the other: row 2 (Odd), row 3 (Odd "
            "2) and row 4 (Odd 3).")


def test_all_that_die_are_told_by_name(flow):
    odd_one(flow, "import os; os._exit(9)")
    with pytest.raises(RuntimeError, match=(
            r"No row went well. row 1 \(Odd\): Its process ended at row 1 "
            r"\(Odd\) with code 9.* Not tried any more")):
        run(flow, ["Odd", "Odd 2", "Odd 3", "A"])
    assert written(flow) == {}


@pytest.mark.parametrize("wired", [True, False])
def test_what_a_step_leaves_open_is_no_error(flow, wired, monkeypatch):
    """It has the log of the child in use, which can't be deleted then. All
    else is gone, such as the table."""
    monkeypatch.setattr(tempfile, "tempdir", str(flow.folder))
    pid = flow.folder / "pid"
    flow.variables("customer = Nobody")
    opens = flow.step("Opens", customer="${customer}", script=ODD_ONE.replace(
        "        DO", f"""        import subprocess, sys
        viewer = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pid)!r}, "w").write(str(viewer.pid))"""))
    flow.add("flograph.io.write_text", "Letter", opens, path="out/${customer}")
    flow.add("flograph.scripting.flow_output", "Out", opens, name="result")
    flow.save()
    ctx = FakeContext()
    spec = flow.registry.get(RUN_FLOW)
    ctx.params = {**spec.default_params(), "project": str(flow.path),
                  "variables": "" if wired else "customer = Odd"}
    try:
        came = compile_run(spec.source, "run-flow")(
            ctx, pd.DataFrame({"customer": ["Odd"]}) if wired else None)
    finally:
        viewer = psutil.Process(int(pid.read_text()))
        for process in [*viewer.children(True), viewer]:
            process.kill()
    assert (came["value"]["value"][0] if wired else came["value"]) == "to Odd"
    assert {path.name for path in flow.folder.glob("flograph-*/**/*")
            if path.is_file()} <= {"child.log"}


def test_the_timeout_is_for_a_row(flow):
    odd_one(flow, "import time; time.sleep(600)")
    came, _ctx = run(flow, ["A", "Odd", "B"], timeout=15)
    assert list(came["status"]) == ["done", "failed", "done"]
    assert "longer than 15 s" in came["message"][1]


class Stopped(Exception):
    pass


def test_stop_leaves_nothing_running(flow, monkeypatch):
    odd_one(flow, "import time; time.sleep(600)")
    started = []
    start = flow_rows.start

    def noted(*args):
        started.append(start(*args))
        return started[-1]

    class Pressed(FakeContext):
        def check_cancelled(self):
            if any("1 of 3" in line for line in self.logs):
                started.append(psutil.Process(started[0].pid).children(True))
                raise Stopped

    monkeypatch.setattr(flow_rows, "start", noted)
    with pytest.raises(Stopped):
        run(flow, ["A", "Odd", "B"], Pressed())
    process, below = started
    assert process.poll() is not None
    assert not any(child.is_running() for child in below)
    assert sorted(written(flow)) == ["A"]


def test_what_the_steps_leave_out_is_one_line_each(flow):
    flow.variables("customer = Nobody")
    read = flow.step("Read sales", script="""
NODE = {"label": "Read", "category": "Test", "version": "1.0", "inputs": [],
        "outputs": [("out", "any")]}
def run(ctx):
    ctx.lost("2 of 9 dates can't be read, such as '31/02/2026'")
    return {"out": 1}
""")
    odd = flow.step("Total", read, customer="${customer}", script="""
NODE = {"label": "Total", "category": "Test", "version": "1.0",
        "inputs": [("value", "any")], "outputs": [("out", "any")]}
PARAMS = [{"name": "customer", "type": "string", "default": ""}]
def run(ctx, value):
    if ctx.params["customer"] != "A":
        ctx.lost(f"{len(ctx.params['customer'])} amounts are no numbers")
    return {"out": "x"}
""")
    flow.add("flograph.io.write_text", "Letter", odd, path="out/${customer}")
    _came, ctx = run(flow, ["A", "BB", "CCC"])
    assert ctx.losses == [
        "In flow.flograph, Read sales: 2 of 9 dates can't be read, such as "
        "'31/02/2026'",
        "In flow.flograph, for 2 of 3 rows, here for row 2, Total: 2 amounts "
        "are no numbers"]


def test_a_folder_that_is_watched_waits_for_all_rows(flow):
    """What is new was new for every row, and for the ones that failed it
    still is the next time."""
    inbox = flow.folder / "inbox"
    inbox.mkdir()
    (inbox / "a.csv").write_text("x")
    flow.variables("customer = Nobody")
    seen = flow.folder / "seen.json"
    watch = flow.add("flograph.io.watch_folder", "Watch", folder=str(inbox),
                     settle_s=0.0, seen_file=str(seen))
    check = flow.step("Check", watch, customer="${customer}",
                      script=ODD_ONE.replace("DO", "raise ValueError('no')")
                      .replace('"to "', 'f"{len(value)} "'))
    flow.add("flograph.io.write_text", "Letter", check, path="out/${customer}")
    run(flow, ["A", "Odd", "B"])
    assert written(flow) == {"A": "1 A", "B": "1 B"}
    run(flow, ["A", "C"], save=False)
    assert written(flow) == {"A": "1 A", "B": "1 B", "C": "1 C"}
    run(flow, ["D"], save=False)
    assert written(flow)["D"] == "0 D"


# --------------------------------------------------------------- the result

def test_the_value_of_a_flow_output(flow):
    flow.variables("n = 1")
    double = flow.step("Double", script="""
NODE = {"label": "Double", "category": "Test", "version": "1.0", "inputs": [],
        "outputs": [("out", "any")]}
PARAMS = [{"name": "n", "type": "string", "default": ""}]
def run(ctx):
    return {"out": 2 * int(ctx.params["n"])}
""", n="${n}")
    answer = flow.add("flograph.scripting.flow_output", "Answer", double,
                      name="twice")
    for node in (double, answer):
        flow.graph.set_drop_output(node.id, True)
    came, _ctx = run(flow, pd.DataFrame({
        "n": [4, 5, 4], "status": ["a", "b", "c"], "value": [0, 0, 0]}),
        output="twice")
    assert list(came.columns) == ["n", "status", "value", "report", "status.1",
                                  "message", "seconds", "value.1"]
    assert list(came["value.1"]) == [8, 10, 8]
    assert came["value.1"].dtype.kind == "i" and list(came["report"]) == [""] * 3


def test_there_is_a_value_without_rows_too(flow):
    letters(flow)
    sales = flow.table([("customer", "text")], [["Acme"]])
    flow.add("flograph.scripting.flow_output", "Out", sales, name="result")
    came, ctx = run(flow, pd.DataFrame({"customer": []}))
    assert list(came) == ["customer", "report", "status", "message",
                          "seconds", "value"]
    assert written(flow) == {}
    no_columns, _ctx = run(flow, pd.DataFrame())
    assert list(no_columns) == ["report", "status", "message", "seconds"]


def test_a_table_for_each_row(flow):
    flow.variables("n = 1")
    make = flow.step("Make", n="${n}", script="""
NODE = {"label": "Make", "category": "Test", "version": "1.0", "inputs": [],
        "outputs": [("out", "any")]}
PARAMS = [{"name": "n", "type": "string", "default": ""}]
def run(ctx):
    import pandas as pd
    return {"out": pd.DataFrame({"n": range(int(ctx.params["n"]))})}
""")
    flow.add("flograph.scripting.flow_output", "Answer", make, name="rows")
    came, _ctx = run(flow, pd.DataFrame({"n": [2, 3]}), output="rows")
    assert [len(value) for value in came["value"]] == [2, 3]


# ------------------------------------------------------------ in a real flow

class Parent:
    """A flow with a table and a Run Flow that takes it."""

    def __init__(self, qtbot, flow, names):
        self.qtbot, self.parent = qtbot, Flow(flow.registry, flow.folder)
        self.parent.path = flow.folder / "parent.flograph"
        rows = self.parent.table([("customer", "text")], [[n] for n in names])
        self.node = self.parent.add(RUN_FLOW, "Statements", rows, "table",
                                    project=str(flow.path))
        self.graph = self.parent.graph

    def press_run(self):
        """Whether Run Flow ran, and what its look at the files found."""
        ran, over, looks = [], [], []
        self.engine.node_started.connect(lambda n, *_: ran.append(n))
        self.engine.run_finished.connect(over.append)
        self.engine.nothing_to_run.connect(lambda _info: over.append(None))
        self.engine.sources_checked.connect(looks.append)
        self.engine.run_all()
        self.qtbot.waitUntil(lambda: bool(over), timeout=90000)
        return self.node.id in ran, looks


def test_the_next_run_tries_again_and_then_leaves_it(qtbot, flow):
    odd_one(flow, "raise ValueError('no address for it')")
    flow.save()
    parent = Parent(qtbot, flow, ["A", "Odd"])
    parent.engine = ExecutionEngine(parent.graph)
    assert parent.press_run()[0]
    assert "rows failed" in parent.graph.nodes[parent.node.id].lost[0]
    again, looks = parent.press_run()
    assert again and looks[0].in_part == [parent.node.id]
    flow.graph.set_code(
        next(n.id for n in flow.graph.nodes.values() if n.label == "Check"),
        ODD_ONE.replace("DO", "pass"))
    flow.save()
    assert parent.press_run()[0]
    assert not parent.graph.nodes[parent.node.id].lost
    assert not parent.press_run()[0]


def test_a_run_with_nobody_there_has_it_in_its_record(qtbot, flow):
    odd_one(flow, "raise ValueError('no address for it')")
    flow.save()
    parent = Parent(qtbot, flow, ["A", "Odd"]).parent
    result = parent.run("--record", str(flow.record))
    assert result.returncode == 0, result.stderr
    record = runlog.read(flow.record)
    assert [step.label for step in record.lost] == ["Statements"]
    assert "1 of 2 rows failed" in record.lost[0].says
    # and what the other row made, which only the child knows
    [made] = record.wrote
    assert made.label == "Statements" and os.path.isfile(made.path)


# ----------------------------------------------------------- the child itself

@pytest.mark.parametrize("wired", [True, False])
def test_a_module_beside_the_project_comes_after_pythons_own(flow, wired):
    """flograph issue #234: started with the project's folder first, a
    random.py that lay there ran in place of Python's. A prices.py is there to
    be found, as it was."""
    (flow.folder / "random.py").write_text("raise SystemExit('not this one')")
    (flow.folder / "prices.py").write_text("")
    step = flow.step("Step", text="${customer}", script=STEP.replace(
        "    ctx.log", "    import prices, random\n    ctx.log"))
    flow.variables("customer = Nobody")
    flow.add("flograph.scripting.flow_output", "Answer", step, name="result")
    if wired:
        assert list(run(flow, ["A"])[0]["value"]) == ["A"]
        return
    flow.save()
    spec = flow.registry.get(RUN_FLOW)
    ctx = FakeContext(params={**spec.default_params(),
                              "project": str(flow.path),
                              "variables": "customer = A"})
    assert compile_run(spec.source, "run-flow")(ctx) == {"value": "A"}


def test_no_value_is_on_the_command_line(flow, monkeypatch):
    letters(flow)
    lines, start = [], flow_rows.subprocess.Popen

    def noted(command, **options):
        lines.append(command)
        return start(command, **options)
    monkeypatch.setattr(flow_rows.subprocess, "Popen", noted)
    run(flow, ["Acme"])
    assert len(lines) == 1 and "Acme" not in " ".join(lines[0])


def in_child(flow, code):
    """Run the half in the child for five customers, after this code. What
    comes back is all that it printed."""
    job = flow.folder / "job"
    job.mkdir()
    (job / flow_rows.JOB).write_text(json.dumps({
        "typed": [], "columns": ["customer"], "others": [], "twice": [],
        "cells": {"customer": ["customer"]}, "output": "", "order": "day",
        "wrote": {}, "failed": False, "headings": ["customer"],
        "lines": {"customer": ["", "customer", ""]},
        "rows": [[n + 1, {"customer": name}, [name]]
                 for n, name in enumerate(FIVE)]}))
    result = flow.in_python("import sys\n"
                            "from flograph.engine import headless, rows_run\n"
                            "do = rows_run._Work._do\n" + code +
                            "\nsys.exit(headless.main(sys.argv[1:]))\n",
                            "--rows", str(job / flow_rows.JOB))
    assert result.returncode == 0, result.stderr
    done = [json.loads(line) for line in
            (job / flow_rows.DONE).read_text().splitlines()]
    assert [line["status"] for line in done if "row" in line] == ["done"] * 5
    return result.stdout


def test_reports_do_not_pile_up_in_memory(flow):
    """Each PDF is printed from a copy of its report, 12 MB with one chart in
    it. Counted as copies that are still there, and not as megabytes."""
    page_with_months(flow, "PDF")
    said = in_child(flow, """
from PySide6.QtGui import QTextDocument
clone = QTextDocument.clone
made, gone = [], []
def counted(self, *parent):
    copy = clone(self, *parent)
    made.append(1)
    copy.destroyed.connect(lambda *_: gone.append(1))
    return copy
def one(self, row):
    print("copies", len(made), len(made) - len(gone))
    return do(self, row)
QTextDocument.clone, rows_run._Work._do = counted, one
""")
    counted = [tuple(map(int, both)) for both in
               re.findall(r"copies (\d+) (\d+)", said)]
    assert len(counted) == 5 and counted[-1][0] >= 4
    assert max(alive for _made, alive in counted) <= 1


def test_every_report_says_when_the_first_read_the_data(flow):
    """They are from one reading, and here a row takes an hour."""
    page_with_months(flow, "HTML")
    in_child(flow, """
import time
now, hours = time.time, []
def one(self, row):
    hours.append(1)
    return do(self, row)
time.time = lambda: now() + 3600 * len(hours)
rows_run._Work._do = one
""")
    said = {re.search(r"Data read on [^<]*", page)[0]
            for page in written(flow).values()}
    assert len(written(flow)) == 5 and len(said) == 1


# --------------------------------------- what is another one's (issue #248)

def lines_of(flow, names, heading="customer", **params):
    """A child that writes the lines of one of these names."""
    flow.variables("customer = Nobody")
    sales = flow.table([(heading, "text")], [[name] for name in names])
    one = flow.add("flograph.transform.filter_rows", "One customer", sales,
                   **params)
    flow.add("flograph.io.write_csv", "Write", one, path="out/${customer}.csv")


@pytest.mark.parametrize("params, run_them", [
    ({"column": "customer", "match": "equals", "value": "${customer}"}, False),
    ({"conditions": "customer = ${customer}"}, False),
    ({"conditions": 'customer = "${customer}"'}, True)])
def test_two_names_that_are_one_number(flow, params, run_them):
    names = ["1,000", "1000", "Acme"]
    lines_of(flow, names, **params)
    came, _ctx = run(flow, names)
    assert came["status"][2] == "done" or not run_them
    assert came["status"][0] == ("done" if run_them else "not run")
    if run_them:
        assert written(flow)["1,000.csv"].split() == ["customer", '"1,000"']
    else:
        assert "for one number" in came["message"][0]
        assert "quotes" in came["message"][0]


def test_a_heading_with_and_in_it_is_looked_at_too(flow):
    names = ["Smith", "Jones", "Smith or Jones"]
    lines_of(flow, names, "Sales and Marketing",
             conditions="Sales and Marketing = ${customer}")
    came, _ctx = run(flow, names)
    assert list(came["status"]) == ["done", "done", "not run"]
    assert written(flow)["Smith.csv"].split("\n")[1] == "Smith"


def test_the_advice_about_a_heading_with_a_hash_is_no_remark(flow):
    names = ["Joanna", "Ann"]
    lines_of(flow, names, "# no", column="# no", match="contains",
             value="${customer}")
    came, _ctx = run(flow, names)
    assert 'write `# no` contains "${customer}" under' in came["message"][1]


def test_a_file_for_everybody_is_no_rows_report(flow):
    flow.variables("customer = Nobody")
    sales = flow.table([("customer", "text")], [["Ann"], ["Bo"]])
    flow.add("flograph.io.write_csv", "Everybody", sales, path="out/all.csv")
    one = flow.add("flograph.transform.filter_rows", "One customer", sales,
                   column="customer", match="equals", value="${customer}")
    flow.add("flograph.scripting.flow_output", "Out", one, name="result")
    came, ctx = run(flow, ["Ann", "Bo"])
    assert list(came["status"]) == ["done", "done"]
    assert list(came["report"]) == ["", ""]
    assert any("Everybody saves is the same for every row" in line
               for line in ctx.logs)
    came, _ctx = run(flow, ["Ann"])             # then it is hers
    assert came["report"][0].endswith("all.csv")
