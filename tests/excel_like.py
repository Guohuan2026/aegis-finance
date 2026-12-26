"""A stand-in for a workbook that Excel saved, for the tests of the native Excel check (M6 increment 6, D-243).

openpyxl writes a formula without its value. Excel writes both. It names itself, the time and the account in the file's
properties, and it writes the sign - in a number format as \\-. `save` does the same to a workbook that openpyxl wrote,
with the values of the test-only evaluator. It shows that the comparison works; it is no evidence about Excel."""

import re
import zipfile
from collections.abc import Callable
from pathlib import Path

from excel_eval import Evaluator
from openpyxl import load_workbook

ACCOUNT = "Someone's Account"
FORMULA = re.compile(r'(<c r="([A-Z]+[0-9]+)"[^>]*><f>[^<]*</f>)<v\s*(?:/>|></v>)')
APP = ('<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
       "<Application>{}</Application><AppVersion>{}</AppVersion></Properties>")  # fmt: skip


def save(path: Path, at: str, application: str = "Microsoft Macintosh Excel", version: str = "16.0300",
         edit: Callable | None = None, stored: dict[tuple[str, str], str | None] | None = None) -> None:  # fmt: skip
    """Open `path`, apply `edit` to the workbook, and save it in place with the value of every formula. `stored`
    replaces what is stored for a cell: a text, or None for no value."""
    wb = load_workbook(path)
    if edit is not None:
        edit(wb)
    wb.save(path)
    ev, stored = Evaluator(wb), stored or {}
    with zipfile.ZipFile(path) as z:
        parts = {i.filename: z.read(i) for i in z.infolist()}
    for n, ws in enumerate(wb.worksheets, start=1):

        def with_value(m: re.Match, sheet: str = ws.title) -> str:
            key = (sheet, m[2])
            value = stored[key] if key in stored else repr(ev.value(*key))
            return m[1] + ("" if value is None else f"<v>{value}</v>")

        name = f"xl/worksheets/sheet{n}.xml"
        parts[name] = FORMULA.sub(with_value, parts[name].decode()).encode()
    parts["xl/styles.xml"] = re.sub(r'formatCode="[^"]*"', lambda m: m[0].replace("-", "\\-"),
                                    parts["xl/styles.xml"].decode()).encode()  # fmt: skip
    parts["docProps/app.xml"] = APP.format(application, version).encode()
    core = re.sub(r"(<dcterms:modified[^>]*>)[^<]*", rf"\g<1>{at}", parts["docProps/core.xml"].decode())
    parts["docProps/core.xml"] = core.replace("openpyxl", ACCOUNT).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
