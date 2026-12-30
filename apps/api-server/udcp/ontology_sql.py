"""SQL over one dataset version's local index (objindex): checks, counts, object reads (ADR-0019 §5).

Every statement is built here from positions (c3, p0) and parameters. Names and values a person or an AI wrote never
become SQL text. `con` is an objindex.connect() connection; `cols` the version's column names in file order.
"""
import json
import re
import sqlite3

from .errors import UdcpError
from .ontology_model import NUMERIC, LinkType, ObjectType, Property, Rule

_SQL_OP = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
PAGE_BYTES = 4 * 1024 * 1024  # of JSON in one answer; a 512 MB process serves several at once
_ESC = (("~", "~0"), ("|", "~1"), ("/", "~2"))  # an object key travels in a URL path: several columns join with |


def key_text(values) -> str:
    out = []
    for v in values:
        s = str(v)
        for raw, esc in _ESC:
            s = s.replace(raw, esc)
        out.append(s)
    return "|".join(out)


def key_parts(key: str, n: int) -> list[str]:
    parts = key.split("|")
    if len(parts) != n:
        raise UdcpError("VAL.NOT_FOUND", f"the key has {n} parts joined with |")
    for raw, esc in reversed(_ESC):
        parts = [p.replace(esc, raw) for p in parts]
    return parts


def same(v) -> list:
    """The stored forms a value may have: '5' in a URL is 5 in an integer column. All go into one indexable IN list."""
    out, s = [str(v)], str(v)
    if re.fullmatch(r"-?(0|[1-9]\d{0,17})", s):
        out.append(int(s))
    elif re.fullmatch(r"-?\d+\.\d+", s):
        out.append(float(s))
    return out


def _in(expr: str, v) -> tuple[str, list]:
    vals = same(v)
    return f"{expr} in ({','.join('?' * len(vals))})", vals


def compare(expr: str, ptype: str, op: str, want) -> tuple[str, list]:
    """One condition, with the operators of a pipeline filter (pipelines._match). Differs from it on purpose: an empty
    cell never satisfies < or >, it is found with `empty` (or `ne`)."""
    if op == "empty":
        return f"{expr} is null", []
    if op == "not_empty":
        return f"{expr} is not null", []
    if op == "contains":
        return f"instr(lower(cast({expr} as text)), lower(?)) > 0", [str(want)]
    if ptype == "boolean":
        if str(want).lower() not in ("true", "false", "1", "0"):
            raise UdcpError("VAL.INVALID_INPUT", "a yes/no property takes true or false")
        want = int(str(want).lower() in ("true", "1"))
    elif ptype in NUMERIC:
        try:
            want = float(str(want).replace(",", ""))
        except ValueError:
            raise UdcpError("VAL.INVALID_INPUT", "a number property takes a number") from None
        if op not in ("eq", "ne"):
            return f"(typeof({expr}) in ('integer', 'real') and {expr} {_SQL_OP[op]} ?)", [want]
    elif op in ("eq", "ne"):
        sql, args = _in(expr, want)
        return (sql, args) if op == "eq" else (f"({expr} is null or not {sql})", args)
    else:
        return f"cast({expr} as text) {_SQL_OP[op]} ?", [str(want)]
    return (f"{expr} = ?", [want]) if op == "eq" else (f"{expr} is not ?", [want]) if op == "ne" else (f"{expr} {_SQL_OP[op]} ?", [want])


def _derived(p: Property, props: dict[str, Property], col) -> tuple[str, list]:
    d = p.derived
    a = col(props[d.a])
    if d.op == "if":
        cond, args = compare(a, props[d.a].type, d.cmp, d.value)
        return f"case when {cond} then ? else ? end", [*args, d.then, d.otherwise]
    if d.op == "year":
        return f"cast(substr({a}, 1, 4) as integer)", []
    if d.op == "month":
        return f"substr({a}, 1, 7)", []
    b, args = (col(props[d.b]), []) if d.b else ("?", [d.value])
    if d.op == "concat":
        return f"{a} || {b}", args
    if d.op == "div":
        return f"{a} * 1.0 / nullif({b}, 0)", args
    return f"{a} {({'add': '+', 'sub': '-', 'mul': '*'})[d.op]} {b}", args


class View:
    """An object type over a version: `inner` is a subquery with one column p{i} per property."""

    def __init__(self, o: ObjectType, cols: list[str]):
        self.o, self.cols = o, cols
        self.props = {p.api_name: p for p in o.properties}
        self.pos = {n: f"p{i}" for i, n in enumerate(self.props)}
        parts, self.args = ["rowid as rid"], []
        for i, p in enumerate(o.properties):
            sql, args = (self.col(p), []) if p.derived is None else _derived(p, self.props, self.col)
            parts.append(f"{sql} as p{i}")
            self.args += args
        parts += [f"{self.column(c)} as k{i}" for i, c in enumerate(o.key)]
        self.select = ", ".join(parts)

    def column(self, name: str) -> str:
        try:
            return f"c{self.cols.index(name)}"
        except ValueError:  # a published version is checked first; a draft check reports missing columns before this
            raise UdcpError("SCHEMA.MISMATCH", "column gone") from None

    def col(self, p: Property) -> str:
        return self.column(p.source_column)

    def prop(self, name: str) -> tuple[str, str]:
        if name not in self.props:
            raise UdcpError("VAL.INVALID_INPUT", f"unknown property {name[:60]!r}")
        return self.pos[name], self.props[name].type

    def violates(self, r: Rule) -> tuple[str, list]:
        """SQL that is true when the object breaks the rule. An empty value breaks only `required`."""
        e, ptype = self.prop(r.property)
        if r.kind == "required":
            return f"{e} is null", []
        if r.kind == "allowed":
            vals = [x for v in r.values for x in (same(v) if not isinstance(v, bool) else [int(v)])]
            return f"({e} is not null and {e} not in ({','.join('?' * len(vals))}))", vals
        if r.kind == "range":
            tests, args = [], []
            for bound, op in ((r.min, "<"), (r.max, ">")):
                if bound is not None:
                    tests.append(f"{e} {op} ?")
                    args.append(bound)
            return f"(typeof({e}) in ('integer', 'real') and ({' or '.join(tests)}))", args
        o, _ = self.prop(r.other)
        return f"({e} is not null and {o} is not null and not ({e} {_SQL_OP[r.op]} {o}))", []

    def unlinked(self, x: LinkType, there: list[str]) -> tuple[str, list]:
        """SQL that is true when the object names one at the other end of x that is not there. Needs the other index
        attached as b (objindex.attach), with these columns."""
        on = [(self.column(c.from_column), f"c{there.index(c.to_column)}") for c in x.on]
        return (f"rid in (select a.rowid from main.t a where {' and '.join(f'a.{m} is not null' for m, _ in on)} "
                f"and not exists (select 1 from b.t x where {' and '.join(f'x.{y} = a.{m}' for m, y in on)}))"), []

    def _where(self, where, only) -> tuple[str, list]:
        """' where ...' over the object's properties; only: one more ready-made (sql, args)."""
        tests = [compare(*self.prop(name), op, want) for name, op, want in where] + ([only] if only else [])
        return (" where " + " and ".join(sql for sql, _ in tests) if tests else ""), [a for _, args in tests for a in args]

    def _from(self, eq: list[tuple[str, object]]) -> tuple[str, list]:
        """eq: source column = value, applied inside so the column's index is used."""
        tests, args = [], []
        for c, v in eq:
            sql, a = _in(self.column(c), v)
            tests.append(sql)
            args += a
        return f"from (select {self.select} from t{' where ' + ' and '.join(tests) if tests else ''})", self.args + args

    def fetch(self, con: sqlite3.Connection, *, eq=(), where=(), only=None, sort: str | None = None, limit: int = 50,
              offset: int = 0) -> tuple[list[dict], int]:
        """(objects, total matching). where: (property, op, value); sort: 'property' or '-property'."""
        src, args = self._from(list(eq))
        cond, targs = self._where(where, only)
        total = con.execute(f"select count(*) {src}{cond}", args + targs).fetchone()[0]
        order = ""
        if sort:
            e, _ = self.prop(sort.removeprefix("-"))
            order = f"{e} is null, {e} {'desc' if sort.startswith('-') else 'asc'}, "
        # which rows first, then their values: sorting must not carry every column of every row
        rids = [r[0] for r in con.execute(f"select rid {src}{cond} order by {order}rid limit ? offset ?", [*args, *targs, limit, offset])]
        viol, vargs = [], []
        for r in self.o.rules:
            sql, a = self.violates(r)
            viol.append(sql)
            vargs += a
        n, k = len(self.props), len(self.o.key)
        fields = [*(f"p{i}" for i in range(n)), *(f"k{i}" for i in range(k)), *viol]
        got, size = {}, 0
        for rid, *r in con.execute(f"select rid, {', '.join(fields)} from (select {self.select} from t where rowid in ({','.join('?' * len(rids))}))",
                                   [*vargs, *self.args, *rids]):
            got[rid] = self._object(r[:n], r[n:n + k], r[n + k:])
            size += len(json.dumps(got[rid], ensure_ascii=False, default=str).encode())
            if size > PAGE_BYTES:
                raise UdcpError("VAL.ONTOLOGY_PAGE_TOO_BIG", f"over {PAGE_BYTES} bytes")
        return [got[rid] for rid in rids], total

    def summary(self, con: sqlite3.Connection, *, where=(), group: list[tuple[str, str]] = (), how: str = "count",
                measure: str | None = None, limit: int = 20) -> tuple[list[tuple], int]:
        """([(group values..., objects, result)], groups in all), largest result first. group: (property, part) with part
        '' | 'month' | 'year'. how: count, or sum | avg | min | max of `measure`. Cells of another type are left out."""
        by = []
        for name, part in group:
            e, ptype = self.prop(name)
            if part and ptype not in ("date", "datetime"):
                raise UdcpError("VAL.INVALID_INPUT", "month and year are parts of a date")
            by.append({"": e, "month": f"substr({e}, 1, 7)", "year": f"substr({e}, 1, 4)"}[part])
        value = "count(*)"
        if how != "count":
            e, ptype = self.prop(measure or "")
            if ptype not in NUMERIC and not (how in ("min", "max") and ptype in ("date", "datetime")):
                raise UdcpError("VAL.INVALID_INPUT", f"{how} takes a number")
            cell = f"case when typeof({e}) in ('integer', 'real') then {e} end" if ptype in NUMERIC else e
            value = f"{({'sum': 'total'}).get(how, how)}({cell})"  # total(): a float, it cannot overflow
        src, args = self._from([])
        cond, targs = self._where(where, None)
        rows = con.execute(f"select {''.join(b + ', ' for b in by)}count(*), {value} {src}{cond}"
                           + (f" group by {', '.join(by)} order by {len(by) + 2} desc limit {int(limit)}" if by else ""), args + targs).fetchall()
        groups = con.execute(f"select count(*) from (select 1 {src}{cond} group by {', '.join(by)})", args + targs).fetchone()[0] if by else 1
        return [(*r[:-1], int(r[-1]) if isinstance(r[-1], float) and r[-1].is_integer() else r[-1]) for r in rows], groups

    def raw(self, con: sqlite3.Connection, eq: list[tuple[str, object]], columns: list[str]) -> tuple | None:
        """Source cells of the first row where every eq holds, None when there is no such row."""
        src, args = self._from(eq)
        return con.execute(f"select {', '.join(self.column(c) for c in columns)} from t where rowid = (select rid {src} limit 1)", args).fetchone()

    def _object(self, vals, key, viol) -> dict:
        props = {p.api_name: _value(v, p.type) for p, v in zip(self.o.properties, vals)}
        title = props.get(self.o.title_property) if self.o.title_property else None
        return {"key": key_text(key), "title": " · ".join(map(str, key)) if title is None else str(title), "properties": props,
                "violations": [{"rule_id": r.id, "label": r.label, "severity": r.severity} for r, v in zip(self.o.rules, viol) if v]}

    def count_violations(self, con: sqlite3.Connection, r: Rule) -> int:
        src, args = self._from([])
        sql, a = self.violates(r)
        return con.execute(f"select count(*) {src} where {sql}", args + a).fetchone()[0]

    def count_values(self, con: sqlite3.Connection, name: str) -> int:
        src, args = self._from([])
        return con.execute(f"select count({self.prop(name)[0]}) {src}", args).fetchone()[0]

    def mistyped(self, con: sqlite3.Connection, p: Property) -> int:
        """Cells that are not of the property's type. They are returned as they are, never hidden as null."""
        c = self.col(p)
        test = {"integer": f"typeof({c}) <> 'integer'", "number": f"typeof({c}) not in ('integer', 'real')",
                "boolean": f"{c} not in (0, 1)", "date": f"{c} not like '____-__-__%'", "datetime": f"{c} not like '____-__-__%'"}.get(p.type)
        return con.execute(f"select count(*) from t where {c} is not null and {test}").fetchone()[0] if test else 0


def _value(v, ptype: str):
    if v is None:
        return None
    if ptype == "boolean" and v in (0, 1):
        return bool(v)
    if ptype == "json" and isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def key_problems(con: sqlite3.Connection, positions: list[int]) -> tuple[int, int]:
    """(rows with an empty key part, key values used more than once), over every row. Compared as text: 5 and '5' are
    the same object in a URL."""
    cs = [f"c{p}" for p in positions]
    empty = con.execute(f"select count(*) from t where {' or '.join(f'{c} is null' for c in cs)}").fetchone()[0]
    dup = con.execute(f"select count(*) from (select 1 from t where {' and '.join(f'{c} is not null' for c in cs)} "
                      f"group by {', '.join(f'cast({c} as text)' for c in cs)} having count(*) > 1)").fetchone()[0]
    return empty, dup


def inclusion(a_path: str, b_path: str, a: list[int], b: list[int], con_of) -> tuple[int, int]:
    """(rows of A with every link column filled, those of them with a match in B). B's columns must be indexed."""
    con = con_of(a_path)
    try:
        con.execute("attach ? as b", (f"file:{b_path}?mode=ro",))
        filled = " and ".join(f"a.c{p} is not null" for p in a)
        on = " and ".join(f"x.c{q} = a.c{p}" for p, q in zip(a, b))
        return con.execute(f"select count(*), coalesce(sum(exists (select 1 from b.t x where {on})), 0) "
                           f"from main.t a where {filled}").fetchone()
    finally:
        con.close()

