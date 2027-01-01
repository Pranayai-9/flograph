"""Run Flow

Runs another `.flograph` project in a separate process and returns the value
from its named Flow Output node. Child flows run with the directory containing
their project as the working directory.

Every Run looks at the child's project file and at the files the child read
last time. If none of them has changed, and neither has anything set here,
this step keeps the value it has and the child is not started. Otherwise the
child hands back the result saved in its own project file if that is still
current, and runs its whole flow if it is not.

If a step in the child left something out, such as a date it couldn't read,
this step says so as well.

Dates like 03/04/2026 are read in the child's own date order. A child saved
before flows had one goes by the order of this flow.

**Always run child** runs the whole child flow on every Run. Tick it for a
child that depends on something no file can show has changed: a database, a
web address, or a Watch Folder.

**One run for each row.** With a table wired in, the child is run once for
each row of it, such as to save one report for each customer. A column gives
its value to the variable of the same name in the child. For a column with
another heading, write a line in **Variables**: `customer = {Customer Name}`,
or `title = Statement for {Customer Name}`.

What comes out is the table, with these columns after its own: `report` (the
file that was saved), `status` (done, failed or not run), `message` (why),
`seconds`, and `value` if the child has a Flow Output with the **Output name**.
A row that fails doesn't stop the others. The Timeout is for each row. The
child's data is read once, and all the reports are made from it.
"""
NODE = {
    "label": "Run Flow",
    "category": "Scripting",
    "version": "1.5",
    "exclusive": True,
    "inputs": [("table", "dataframe", {"optional": True})],
    "outputs": [("value", "any")],
}
PARAMS = [
    {"name": "project", "type": "file_open", "label": "Project",
     "default": "", "placeholder": "A .flograph or .flowf project"},
    {"name": "output", "type": "string", "label": "Output name",
     "default": "result"},
    {"name": "timeout", "type": "int", "label": "Timeout (seconds)",
     "default": 3600, "min": 1, "max": 86400},
    {"name": "always_run", "type": "bool", "label": "Always run child",
     "default": False},
    {"name": "variables", "type": "text", "label": "Variables",
     "default": "", "placeholder": "one name=value per line\n"
                                   "with a table: customer={Customer Name}"},
]


def run(ctx, table=None):
    import json
    import pickle
    import time
    from pathlib import Path

    from flograph.core import dates
    from flograph.engine import flow_rows
    from flograph.sources import note_reads

    project_text = str(ctx.params.get("project", "")).strip()
    if not project_text:
        raise ValueError("choose a .flograph project")
    project = Path(project_text).expanduser().resolve()
    if not project.is_file():
        raise FileNotFoundError(f"child project does not exist: {project}")
    if project.suffix.lower() not in {".flograph", ".flowf"}:
        raise ValueError("choose a .flograph or .flowf project")
    output_name = str(ctx.params.get("output", "")).strip()
    if not output_name and table is None:
        raise ValueError("enter the name of a Flow Output in the child project")
    timeout = int(ctx.params.get("timeout", 3600))
    if timeout < 1:
        raise ValueError("timeout must be at least one second")

    variables = {}
    for line_number, line in enumerate(
            str(ctx.params.get("variables", "") or "").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or not name.isidentifier():
            raise ValueError(
                f"Variables line {line_number} must be name=value")
        variables[name] = value.strip()

    if table is not None:
        return {"value": flow_rows.run(ctx, table, project, variables,
                                       output_name, timeout)}

    with flow_rows.scratch_folder("flograph-child-") as scratch:
        output_file = Path(scratch) / "output.pkl"
        log_file = Path(scratch) / "child.log"
        args = [
            str(project),
            "--capture-output", output_name,
            "--capture-file", str(output_file),
            "--date-order", dates.order(),
        ]
        for name, value in variables.items():
            args.extend(("--var", f"{name}={value}"))
        if ctx.params.get("always_run"):
            args.append("--always-run")
        started = time.monotonic()
        with log_file.open("w", encoding="utf-8", errors="replace") as log:
            process = flow_rows.start(args, project.parent, log)
            try:
                while process.poll() is None:
                    ctx.check_cancelled()
                    if time.monotonic() - started >= timeout:
                        raise TimeoutError(
                            f"child flow exceeded its {timeout}s timeout")
                    time.sleep(0.1)
            except BaseException:
                flow_rows.stop(process)
                raise
            return_code = process.returncode

        for line in flow_rows.last_words(log_file):
            ctx.log(line)
        if return_code:
            raise RuntimeError(
                f"child flow exited with status {return_code}; see its log")
        if not output_file.is_file():
            raise RuntimeError("child flow finished without a captured output")
        try:
            with output_file.open("rb") as stream:
                value = pickle.load(stream)
        except Exception as exc:
            raise RuntimeError(f"couldn't read child flow output: {exc}") from exc
        # What the child read counts as read by this step, so a file that
        # changes behind a child flow nobody has touched is noticed as well.
        # A child that could not say costs only that, not the value it made.
        try:
            with open(f"{output_file}.reads", encoding="utf-8") as stream:
                note_reads(json.load(stream))
        except (OSError, ValueError):
            pass
        try:
            with open(f"{output_file}.lost", encoding="utf-8") as stream:
                lost = json.load(stream)
        except (OSError, ValueError):
            lost = []
        for line in lost:
            ctx.lost(f"In {project.name}, {line}")
    return {"value": value}
