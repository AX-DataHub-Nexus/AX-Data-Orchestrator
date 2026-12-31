"""The ontology definition document (ADR-0019 §3) and the checks that need no data."""
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .errors import UdcpError

ApiName = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
Label = Field(min_length=1, max_length=100)
Text = Field(default="", max_length=500)
Column = Field(min_length=1, max_length=300)
PropertyType = Literal["string", "integer", "number", "boolean", "date", "datetime", "enum", "json"]
Op = Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "empty", "not_empty"]  # as in pipeline filters
Scalar = str | int | float | bool
NUMERIC = ("integer", "number")
MAX_OBJECTS, MAX_LINKS, MAX_PROPERTIES = 30, 60, 200
MAX_DEFINITION = 512 * 1024  # bytes; 30 objects of 25 columns with a rule on each take 393 KB
MAX_RULES = 1000  # in all: the check scans every row once per rule
MAX_ALLOWED = 5000  # values of `allowed` rules per object type: each takes up to 2 of SQLite's 32,766 variables in one read
MAX_OBJECT_RULES = 400
MAX_DERIVED, MAX_TEXT = 20, 200  # per object type; characters in a derived property's own text
MAX_INDEXES = 20  # column groups per object type
AI_CALLS = 4  # per extraction


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Derived(Strict):
    """A value computed from other properties of the same object. b or value is the second operand.
    add|sub|mul|div: numbers · concat: text · year|month: of a date (month is '2026-12') ·
    if: when `a cmp value` holds then `then`, else `otherwise`."""
    op: Literal["add", "sub", "mul", "div", "concat", "year", "month", "if"]
    a: str
    b: str | None = None
    value: Scalar | None = None
    cmp: Op | None = None
    then: Scalar | None = None
    otherwise: Scalar | None = None


class Property(Strict):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    api_name: str = ApiName
    label: str = Label
    description: str = Text
    source_column: str | None = Field(default=None, max_length=300)  # null only when derived
    type: PropertyType
    unit: str = Field(default="", max_length=20)
    pii: bool = False
    derived: Derived | None = None


class Rule(Strict):
    """required · range (min and/or max) · allowed (values) · compare (property op other). Shown, never enforced here."""
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    label: str = Label
    severity: Literal["info", "warn", "block"] = "info"
    kind: Literal["required", "range", "allowed", "compare"]
    property: str
    min: float | None = None
    max: float | None = None
    values: list[Scalar] | None = Field(default=None, min_length=1, max_length=100)
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte"] | None = None
    other: str | None = None

    @model_validator(mode="after")
    def _shape(self):
        ok = {"required": True, "range": self.min is not None or self.max is not None, "allowed": bool(self.values),
              "compare": bool(self.op and self.other)}[self.kind]
        if not ok:
            raise ValueError(f"{self.kind} rule is missing its settings")
        return self


class ObjectType(Strict):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    api_name: str = ApiName
    label: str = Label
    description: str = Text
    dataset_id: uuid.UUID
    key: list[str] = Field(max_length=3)  # source columns; may be empty only in a proposal nobody accepted yet
    title_property: str | None = None
    properties: list[Property] = Field(min_length=1, max_length=MAX_PROPERTIES)
    rules: list[Rule] = Field(default_factory=list, max_length=MAX_OBJECT_RULES)


class ColumnPair(Strict):
    from_column: str = Column
    to_column: str = Column


class LinkType(Strict):
    """from -> to, each `from` object has at most one `to` object. N:M is an object type of its own with two links."""
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    api_name: str = ApiName
    label: str = Label
    description: str = Text
    from_id: uuid.UUID  # object type ids
    to_id: uuid.UUID
    on: list[ColumnPair] = Field(min_length=1, max_length=3)  # source columns
    cardinality: Literal["1:1", "N:1"] = "N:1"


class RuleProposal(Strict):
    """A business rule proposed on its own (AI): accepting adds it to that object type."""
    object_type_id: uuid.UUID
    rule: Rule


class Definition(Strict):
    object_types: list[ObjectType] = Field(default_factory=list, max_length=MAX_OBJECTS)
    link_types: list[LinkType] = Field(default_factory=list, max_length=MAX_LINKS)

    def object(self, oid) -> ObjectType | None:
        return next((o for o in self.object_types if str(o.id) == str(oid)), None)


def _unique(names: list[str], what: str) -> None:
    dup = next((n for n in names if names.count(n) > 1), None)
    if dup:
        raise UdcpError("VAL.ONTOLOGY_NAME_TAKEN", f"{what} {dup}")


def check_object(o: ObjectType) -> None:
    """Names, references and types inside one object type. Raises a catalog code."""
    def bad(why: str):
        raise UdcpError("VAL.INVALID_INPUT", f"{o.api_name}: {why}")
    if not o.key:
        raise UdcpError("VAL.ONTOLOGY_KEY_REQUIRED", o.api_name)
    if len(set(o.key)) != len(o.key):
        bad("the key names a column twice")
    _unique([p.api_name for p in o.properties], "property")
    props = {p.api_name: p for p in o.properties}
    columns = {p.source_column for p in o.properties if p.source_column}
    if not set(o.key) <= columns:
        bad("every key column needs a property")
    if o.title_property is not None and o.title_property not in props:
        bad("unknown title property")
    for p in o.properties:
        d = p.derived
        if (d is None) == (p.source_column is None):
            bad(f"{p.api_name} is either a source column or derived")
        if d is None:
            continue
        used = [props.get(x) for x in (d.a, d.b) if x is not None]
        if any(x is None or x.derived for x in used):
            bad(f"{p.api_name} may use only plain properties of the same object")
        if d.op in ("add", "sub", "mul", "div") and (any(x.type not in NUMERIC for x in used)
                                                     or (d.b is None and (isinstance(d.value, (str, bool)) or d.value is None))):
            bad(f"{p.api_name} calculates with numbers only")
        if d.op == "concat" and d.b is None and d.value is None or d.op == "if" and d.cmp is None:
            bad(f"{p.api_name} is missing a setting")
        if d.op in ("year", "month") and used[0].type not in ("date", "datetime"):
            bad(f"{p.api_name} needs a date")
    for r in o.rules:
        p, other = props.get(r.property), props.get(r.other or "")
        if p is None or (r.kind == "compare" and other is None):
            bad(f"rule on an unknown property {r.property}")
        if r.kind == "range" and p.type not in NUMERIC:
            bad(f"range on {r.property}, which is not a number")
        if r.kind == "compare" and (p.type in NUMERIC) != (other.type in NUMERIC):
            bad(f"{r.property} and {r.other} cannot be compared")


def check_link(link: LinkType, d: Definition) -> None:
    a, b = d.object(link.from_id), d.object(link.to_id)
    if a is None or b is None:
        raise UdcpError("VAL.ONTOLOGY_LINK_TARGET", link.api_name)
    for side, cols in ((a, [c.from_column for c in link.on]), (b, [c.to_column for c in link.on])):
        if not set(cols) <= {p.source_column for p in side.properties if p.source_column}:
            raise UdcpError("VAL.INVALID_INPUT", f"{link.api_name}: a link column is not a property of {side.api_name}")


def index_columns(d: Definition, o: ObjectType) -> set[tuple[str, ...]]:
    """Column groups of o's dataset that lookups go through: its key and its side of every link."""
    out = {tuple(o.key)}
    for x in d.link_types:
        if x.from_id == o.id:
            out.add(tuple(c.from_column for c in x.on))
        if x.to_id == o.id:
            out.add(tuple(c.to_column for c in x.on))
    return out


def check_size(d: Definition) -> None:
    """What a read or a check costs, refused when a draft is saved. Not Field limits: those cannot say why in Korean."""
    if len(d.object_types) > MAX_OBJECTS or len(d.link_types) > MAX_LINKS or sum(len(o.rules) for o in d.object_types) > MAX_RULES:
        raise UdcpError("VAL.ONTOLOGY_TOO_BIG", f"over {MAX_OBJECTS} object types, {MAX_LINKS} links or {MAX_RULES} rules")
    for o in d.object_types:
        if len(o.rules) > MAX_OBJECT_RULES or sum(len(r.values or ()) for r in o.rules) > MAX_ALLOWED or len(index_columns(d, o)) > MAX_INDEXES:
            raise UdcpError("VAL.ONTOLOGY_TOO_BIG", f"{o.api_name}: over {MAX_OBJECT_RULES} rules, {MAX_ALLOWED} allowed values or {MAX_INDEXES} link columns")
        derived = [p.derived for p in o.properties if p.derived]
        own = [v for x in derived for v in (x.value, x.then, x.otherwise)]
        if len(derived) > MAX_DERIVED or any(isinstance(v, str) and len(v) > MAX_TEXT or isinstance(v, int) and abs(v) >= 2**63 for v in own):
            raise UdcpError("VAL.ONTOLOGY_DERIVED_LIMIT", f"{o.api_name}: over {MAX_DERIVED} derived properties or {MAX_TEXT} characters")


def check(d: Definition, published: Definition | None = None) -> None:
    check_size(d)
    _unique([o.api_name for o in d.object_types], "object type")
    _unique([x.api_name for x in d.link_types], "link type")
    _unique([str(x.id) for x in [*d.object_types, *d.link_types]], "id")
    for o in d.object_types:
        check_object(o)
    for x in d.link_types:
        check_link(x, d)
    if published:  # apps and scripts call objects by api_name: it never changes once published
        def names(v: Definition) -> dict:
            return {x.id: x.api_name for x in [*v.object_types, *v.link_types, *(p for o in v.object_types for p in o.properties)]}
        now = names(d)
        for i, name in names(published).items():
            if now.get(i, name) != name:
                raise UdcpError("VAL.ONTOLOGY_NAME_FIXED", f"{name} -> {now[i]}")
