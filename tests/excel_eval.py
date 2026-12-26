"""A test-only evaluator for the workbook's restricted formula subset (R7; D-045). It recomputes a workbook from
its own formulas, so the tests can compare the formulas with the Python engine before LibreOffice is available
(H7). It is not E4: the LibreOffice recalculation of increment 6 is. Stricter than Excel on purpose: a formula
that reads an empty cell, text, or a function outside the subset is an error here, not a silent zero. Dates
are Excel serial numbers in the 1900 system, valid from 1 March 1900 (slice 5b, D-046)."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import get_column_letter, range_boundaries

FUNCTIONS = frozenset({"SUM", "MIN", "MAX", "IF", "AND", "OR", "ABS", "DATE", "YEAR", "MONTH", "DAY", "INT"})
EPOCH = date(1899, 12, 30)  # serial 0 in the 1900 system, for dates from 1 March 1900


def serial(d: date) -> float:
    """A date as an Excel serial number."""
    return float((d - EPOCH).days)


def day(x: float) -> date:
    """An Excel serial number as a date (its whole part, as Excel takes it)."""
    return EPOCH + timedelta(days=math.floor(x))


def excel_date(y: float, m: float, d: float) -> float:
    """DATE(y, m, d) as Excel computes it: months beyond 12 or below 1 move the year, days beyond the month
    (or 0 and below) move the month."""
    y, m, d = int(y), int(m), int(d)
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return serial(date(y, m, 1) + timedelta(days=d - 1))


PRECEDENCE = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "+": 2, "-": 2, "*": 3, "/": 3}
COMPARE = {"=": lambda x, y: x == y, "<>": lambda x, y: x != y, "<": lambda x, y: x < y, ">": lambda x, y: x > y,
           "<=": lambda x, y: x <= y, ">=": lambda x, y: x >= y}  # fmt: skip
ARITHMETIC = {"+": lambda x, y: x + y, "-": lambda x, y: x - y, "*": lambda x, y: x * y, "/": lambda x, y: x / y}


def functions_used(formula: str) -> set[str]:
    """The function names in a formula."""
    return {t.value[:-1].upper() for t in Tokenizer(formula).items if t.type == Token.FUNC and t.subtype == Token.OPEN}


def parse(formula: str):
    """The formula as a tree: ("num", x) | ("bool", b) | ("ref", sheet, ref) | ("neg", node) |
    ("bin", op, left, right) | ("call", name, [args])."""
    tokens = [t for t in Tokenizer(formula).items if t.type != Token.WSPACE]
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take():
        nonlocal pos
        token = peek()
        if token is None:
            raise ValueError(f"{formula}: unexpected end")
        pos += 1
        return token

    def expression(lowest: int = 1):
        left = unary()
        while (t := peek()) is not None and t.type == Token.OP_IN and PRECEDENCE.get(t.value, 0) >= lowest:
            take()
            if t.value not in PRECEDENCE:
                raise ValueError(f"{formula}: operator {t.value!r} is outside the subset")
            left = ("bin", t.value, left, expression(PRECEDENCE[t.value] + 1))
        return left

    def unary():
        t = peek()
        if t is not None and t.type == Token.OP_PRE:
            take()
            node = unary()
            return ("neg", node) if t.value == "-" else node
        return primary()

    def primary():
        t = take()
        if t.type == Token.OPERAND and t.subtype == Token.NUMBER:
            return ("num", float(t.value))
        if t.type == Token.OPERAND and t.subtype == Token.LOGICAL:
            return ("bool", t.value.upper() == "TRUE")
        if t.type == Token.OPERAND and t.subtype == Token.RANGE:
            sheet, _, ref = t.value.rpartition("!")
            return ("ref", sheet.strip("'"), ref.replace("$", ""))
        if t.type == Token.FUNC and t.subtype == Token.OPEN:
            name, args = t.value[:-1].upper(), []
            if name not in FUNCTIONS:
                raise ValueError(f"{formula}: function {name} is outside the subset")
            if peek() is not None and peek().type == Token.FUNC and peek().subtype == Token.CLOSE:
                take()
                return ("call", name, args)
            while True:
                args.append(expression())
                sep = take()
                if sep.type == Token.FUNC and sep.subtype == Token.CLOSE:
                    return ("call", name, args)
                if not (sep.type == Token.SEP and sep.subtype == Token.ARG):
                    raise ValueError(f"{formula}: unexpected {sep.value!r}")
        if t.type == Token.PAREN and t.subtype == Token.OPEN:
            node = expression()
            close = take()
            if not (close.type == Token.PAREN and close.subtype == Token.CLOSE):
                raise ValueError(f"{formula}: unbalanced parentheses")
            return node
        raise ValueError(f"{formula}: unsupported token {t.value!r} ({t.type} {t.subtype})")

    if not formula.startswith("="):
        raise ValueError(f"not a formula: {formula!r}")
    tree = expression()
    if pos != len(tokens):
        raise ValueError(f"{formula}: unparsed tail from token {pos}")
    return tree


class Evaluator:
    """Values of a workbook's cells (openpyxl, loaded with formulas), recomputed from its formulas."""

    def __init__(self, workbook):
        self.workbook = workbook
        self.cache: dict[tuple[str, str], object] = {}
        self.busy: set[tuple[str, str]] = set()

    def value(self, sheet: str, cell: str):
        key = (sheet, cell)
        if key in self.cache:
            return self.cache[key]
        if key in self.busy:
            raise ValueError(f"circular reference at {sheet}!{cell}")
        raw = self.workbook[sheet][cell].value
        self.busy.add(key)
        try:
            if isinstance(raw, str) and raw.startswith("="):
                result = self.evaluate(parse(raw), sheet)
            elif isinstance(raw, int | float) and not isinstance(raw, bool):
                result = float(raw)
            elif isinstance(raw, datetime | date):  # a date-formatted number, as openpyxl reads it back
                result = serial(raw.date() if isinstance(raw, datetime) else raw)
            else:
                raise ValueError(f"{sheet}!{cell} is read by a formula but holds {raw!r}")
        finally:
            self.busy.discard(key)
        self.cache[key] = result
        return result

    def cells(self, sheet: str, ref: str) -> list:
        lo_col, lo_row, hi_col, hi_row = range_boundaries(ref)
        return [self.value(sheet, f"{get_column_letter(c)}{r}") for r in range(lo_row, hi_row + 1)
                for c in range(lo_col, hi_col + 1)]  # fmt: skip

    def evaluate(self, node, sheet: str):
        kind = node[0]
        if kind in ("num", "bool"):
            return node[1]
        if kind == "ref":
            target = node[1] or sheet
            return self.cells(target, node[2]) if ":" in node[2] else self.value(target, node[2])
        if kind == "neg":
            return -self.number(node[1], sheet)
        if kind == "bin":
            op, left, right = node[1], self.number(node[2], sheet), self.number(node[3], sheet)
            return COMPARE[op](left, right) if op in COMPARE else ARITHMETIC[op](left, right)
        name, args = node[1], node[2]
        if name == "IF":  # lazy, as in Excel: only the branch taken is evaluated
            if len(args) != 3:
                raise ValueError("IF needs three arguments here")
            return self.evaluate(args[1] if self.evaluate(args[0], sheet) else args[2], sheet)
        values = []
        for arg in args:
            v = self.evaluate(arg, sheet)
            values.extend(v if isinstance(v, list) else [v])
        if name in ("AND", "OR"):
            return all(values) if name == "AND" else any(values)
        numbers = [self.check(v) for v in values]
        if name == "ABS":
            return abs(numbers[0])
        if name == "INT":
            return float(math.floor(numbers[0]))
        if name == "DATE":
            return excel_date(*numbers)
        if name in ("YEAR", "MONTH", "DAY"):
            d = day(numbers[0])
            return float({"YEAR": d.year, "MONTH": d.month, "DAY": d.day}[name])
        return {"SUM": sum, "MIN": min, "MAX": max}[name](numbers)

    def number(self, node, sheet: str) -> float:
        return self.check(self.evaluate(node, sheet))

    @staticmethod
    def check(v) -> float:
        if isinstance(v, bool) or not isinstance(v, float):
            raise ValueError(f"expected a number, got {v!r}")
        return v
