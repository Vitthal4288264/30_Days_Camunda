"""A small stand-in for FEEL and for Zeebe variable scopes, standard library only.

This is NOT Camunda's engine (Camunda 8 evaluates FEEL with feel-scala). It implements only the slice of FEEL that
the models in this repo use, following the 8.10 docs pages listed in docs/day06_feel_notes.md. Anything outside the
slice raises FeelSubsetError, so a test fails loudly instead of quietly evaluating something else.

Semantics encoded here, each taken from a docs page:
- A missing variable, or a path into something that is not there, is null.
- Comparing values of different types gives null. `=` and `!=` against null never give null: null = null is true,
  any other value = null is false.
- `and` / `or` use three-valued logic: one false decides `and`, one true decides `or`, otherwise a non-boolean
  operand makes the result null.
- `if c then a else b` takes `b` when `c` is anything but true, null included.
- A static value (no leading `=`) is the text itself.

Two helpers model variable scopes and mappings from the Variables page: Scope.propagate, apply_input_mappings and
complete_job.

Day 23 added the pieces a batch needs, from the 8.10 data types, list expressions and list functions pages: list
literals `[1, 2]`, context literals `{a: 1}`, a filter `list[condition]` that assigns each element to `item` (and
lets a context element's keys be read by name), a literal index `list[1]` (the first element; a negative index counts
from the end), and `count(list)`. A filter on null is null; a filter on anything else that is not a list is outside the
slice. Older snapshot folders keep the copy of this file they had on their day.

Day 25 added the numbers a decision needs, from the 8.10 numeric and list function pages: `floor(n)` (rounds toward
minus infinity) and `min` / `max`, which take one list or a sequence of values (`min([1, 2])`, `min(1, 2)`). The
elements have to be all numbers or all strings; anything else, an empty list, or a null element gives null (that
last part is my reading: the pages do not say). Numbers are Python ints and floats here, while the engine uses
decimals (the data types page lists java.math.BigDecimal), so tests keep to values both represent exactly.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

KEYWORDS = {
    "null", "true", "false", "function", "if", "then", "else", "for", "return", "between", "instance", "of", "not",
    "in", "and", "or", "some", "every", "satisfies",
}
_MULTI_WORD = (("instance", "of"), ("get", "or", "else"), ("is", "defined"))
_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<number>\d+\.\d+|\.\d+|\d+)
  | (?P<string>"(?:[^"\\]|\\.)*")
  | (?P<quoted>`[^`]+`)
  | (?P<word>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op><=|>=|!=|[=<>+\-*/(),.\[\]{}:])
    """,
    re.VERBOSE,
)


class FeelSubsetError(ValueError):
    """The expression uses syntax outside the slice of FEEL this stand-in understands."""


# ---- tokens and parser ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[tuple[str, Any]]:
    tokens: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise FeelSubsetError(f"cannot read {text[pos:pos + 12]!r} in {text!r}")
        pos, kind, value = match.end(), match.lastgroup, match.group()
        if kind == "ws":
            continue
        if kind == "number":
            tokens.append(("number", float(value) if "." in value else int(value)))
        elif kind == "string":
            tokens.append(("string", re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), value[1:-1])))
        elif kind == "quoted":
            tokens.append(("name", value[1:-1]))
        elif kind == "word":
            tokens.append(("word", value))
        else:
            tokens.append(("op", value))
    return _merge_multi_word(tokens)


def _merge_multi_word(tokens: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    merged: list[tuple[str, Any]] = []
    i = 0
    while i < len(tokens):
        for words in _MULTI_WORD:
            chunk = tokens[i:i + len(words)]
            if tuple(v for k, v in chunk if k == "word") == words and len(chunk) == len(words):
                merged.append(("word", " ".join(words)))
                i += len(words)
                break
        else:
            merged.append(tokens[i])
            i += 1
    return merged


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = _tokenize(text)
        self.pos = 0

    def peek(self) -> tuple[str, Any] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> tuple[str, Any]:
        token = self.peek()
        if token is None:
            raise FeelSubsetError(f"unexpected end of {self.text!r}")
        self.pos += 1
        return token

    def at(self, kind: str, value: Any) -> bool:
        return self.peek() == (kind, value)

    def expect(self, kind: str, value: Any) -> None:
        if self.take() != (kind, value):
            raise FeelSubsetError(f"expected {value!r} in {self.text!r}")

    def parse(self):
        node = self.expression()
        if self.peek() is not None:
            raise FeelSubsetError(f"unexpected {self.peek()[1]!r} in {self.text!r}")
        return node

    def expression(self):
        if self.at("word", "if"):
            self.take()
            condition = self.expression()
            self.expect("word", "then")
            then = self.expression()
            self.expect("word", "else")
            return ("if", condition, then, self.expression())
        return self.disjunction()

    def disjunction(self):
        node = self.conjunction()
        while self.at("word", "or"):
            self.take()
            node = ("or", node, self.conjunction())
        return node

    def conjunction(self):
        node = self.comparison()
        while self.at("word", "and"):
            self.take()
            node = ("and", node, self.comparison())
        return node

    def comparison(self):
        node = self.additive()
        token = self.peek()
        if token and token[0] == "op" and token[1] in ("=", "!=", "<", "<=", ">", ">="):
            self.take()
            return ("cmp", token[1], node, self.additive())
        if token == ("word", "instance of"):
            self.take()
            kind, name = self.take()
            if kind != "word" or name not in _TYPES:
                raise FeelSubsetError(f"unsupported type {name!r} in {self.text!r}")
            return ("instance", node, name)
        return node

    def additive(self):
        node = self.multiplicative()
        while (token := self.peek()) and token[0] == "op" and token[1] in "+-":
            self.take()
            node = ("arith", token[1], node, self.multiplicative())
        return node

    def multiplicative(self):
        node = self.unary()
        while (token := self.peek()) and token[0] == "op" and token[1] in "*/":
            self.take()
            node = ("arith", token[1], node, self.unary())
        return node

    def unary(self):
        if self.at("op", "-"):
            self.take()
            return ("arith", "-", ("lit", 0), self.unary())
        return self.postfix()

    def postfix(self):
        node = self.primary()
        while self.at("op", ".") or self.at("op", "["):
            if self.take() == ("op", "["):
                condition = self.expression()
                self.expect("op", "]")
                node = ("filter", node, condition)
                continue
            kind, name = self.take()
            if kind not in ("word", "name"):
                raise FeelSubsetError(f"expected a name after '.' in {self.text!r}")
            node = ("path", node, name)
        return node

    def primary(self):
        kind, value = self.take()
        if kind in ("number", "string"):
            return ("lit", value)
        if kind == "name":
            return ("var", value)
        if (kind, value) == ("op", "("):
            node = self.expression()
            self.expect("op", ")")
            return node
        if (kind, value) == ("op", "["):
            items = []
            while not self.at("op", "]"):
                items.append(self.expression())
                if not self.at("op", "]"):
                    self.expect("op", ",")
            self.take()
            return ("list", items)
        if (kind, value) == ("op", "{"):
            entries = []
            while not self.at("op", "}"):
                key_kind, key = self.take()
                if key_kind not in ("word", "name", "string"):
                    raise FeelSubsetError(f"expected a key in a context in {self.text!r}")
                self.expect("op", ":")
                entries.append((key, self.expression()))
                if not self.at("op", "}"):
                    self.expect("op", ",")
            self.take()
            return ("context", entries)
        if kind == "word":
            if value in ("true", "false"):
                return ("lit", value == "true")
            if value == "null":
                return ("lit", None)
            if value in _FUNCTIONS:
                self.expect("op", "(")
                args = [self.expression()]
                while self.at("op", ","):
                    self.take()
                    args.append(self.expression())
                self.expect("op", ")")
                arity = _FUNCTIONS[value]
                if arity is not None and len(args) != arity:  # None: one or more, a list or a sequence
                    raise FeelSubsetError(f"{value}() takes {arity} argument(s) in {self.text!r}")
                return ("call", value, args)
            if value in KEYWORDS:
                raise FeelSubsetError(f"keyword {value!r} not supported here in {self.text!r}")
            return ("var", value)
        raise FeelSubsetError(f"unexpected {value!r} in {self.text!r}")


_FUNCTIONS = {"not": 1, "is defined": 1, "get or else": 2, "count": 1, "floor": 1, "min": None, "max": None}
_TYPES = {"number", "string", "boolean", "list", "context", "Any"}


def parse(expression: str):
    """Parse an expression (the text after the leading '='); raises FeelSubsetError outside the slice."""
    return _Parser(expression).parse()


# ---- evaluation ------------------------------------------------------------------------------------


def _kind(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "string", list: "list", dict: "context"}.get(type(value), "other")


def _truth(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _compare(op: str, left: Any, right: Any) -> bool | None:
    if op in ("=", "!="):
        if left is None or right is None:  # the null check: always true or false
            equal = left is None and right is None
        elif _kind(left) != _kind(right):
            return None
        else:
            equal = left == right
        return equal if op == "=" else not equal
    if _kind(left) not in ("number", "string") or _kind(left) != _kind(right):
        return None
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]


def _arith(op: str, left: Any, right: Any) -> Any:
    if op == "+" and _kind(left) == _kind(right) == "string":
        return left + right
    if _kind(left) != "number" or _kind(right) != "number":
        return None
    if op == "/" and right == 0:
        return None
    return {"+": left + right, "-": left - right, "*": left * right, "/": left / right if right else None}[op]


def _eval(node, variables: dict[str, Any]) -> Any:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "var":
        return variables.get(node[1])
    if kind == "path":
        base = _eval(node[1], variables)
        return base.get(node[2]) if isinstance(base, dict) else None
    if kind == "list":
        return [_eval(item, variables) for item in node[1]]
    if kind == "context":
        entries: dict[str, Any] = {}
        for key, value in node[1]:  # an entry may read the entries before it
            entries[key] = _eval(value, {**variables, **entries})
        return entries
    if kind == "filter":
        base = _eval(node[1], variables)
        if base is None:
            return None
        if not isinstance(base, list):
            raise FeelSubsetError("a filter on something that is not a list is outside this stand-in")
        condition = node[2]
        if condition[0] == "arith" and condition[1:3] == ("-", ("lit", 0)) and condition[3][0] == "lit":
            condition = ("lit", -condition[3][1])  # the parser reads -1 as 0 - 1
        if condition[0] == "lit" and _kind(condition[1]) == "number":  # list[1]: an index, counted from 1
            index = int(condition[1])
            return base[index - 1 if index > 0 else index] if 0 < abs(index) <= len(base) else None
        return [
            element for element in base
            if _eval(condition, {**variables, **(element if isinstance(element, dict) else {}), "item": element}) is True
        ]
    if kind == "cmp":
        return _compare(node[1], _eval(node[2], variables), _eval(node[3], variables))
    if kind == "arith":
        return _arith(node[1], _eval(node[2], variables), _eval(node[3], variables))
    if kind == "and":
        left, right = _truth(_eval(node[1], variables)), _truth(_eval(node[2], variables))
        return False if left is False or right is False else True if left and right else None
    if kind == "or":
        left, right = _truth(_eval(node[1], variables)), _truth(_eval(node[2], variables))
        return True if left or right else False if left is False and right is False else None
    if kind == "if":
        return _eval(node[2] if _eval(node[1], variables) is True else node[3], variables)
    if kind == "instance":
        value = _eval(node[1], variables)
        return value is not None if node[2] == "Any" else _kind(value) == node[2]
    args = [_eval(arg, variables) for arg in node[2]]
    if node[1] == "not":
        return None if _truth(args[0]) is None else not args[0]
    if node[1] == "is defined":
        return args[0] is not None
    if node[1] == "count":
        return len(args[0]) if isinstance(args[0], list) else None
    if node[1] == "floor":
        return math.floor(args[0]) if _kind(args[0]) == "number" else None
    if node[1] in ("min", "max"):
        items = args[0] if len(args) == 1 and isinstance(args[0], list) else args
        if not items or len({_kind(item) for item in items}) != 1 or _kind(items[0]) not in ("number", "string"):
            return None
        return min(items) if node[1] == "min" else max(items)
    return args[0] if args[0] is not None else args[1]  # get or else


def evaluate(expression: str, variables: dict[str, Any] | None = None) -> Any:
    """Evaluate a model attribute: '=...' is FEEL, anything else is a static value."""
    text = expression.strip()
    if not text.startswith("="):
        return text
    return _eval(parse(text[1:]), variables or {})


# ---- scopes and mappings ---------------------------------------------------------------------------


def set_path(target: dict[str, Any], path: str, value: Any) -> None:
    """Write value at a dotted path, creating contexts on the way (replacing anything that is not one)."""
    *parents, leaf = path.split(".")
    for name in parents:
        if not isinstance(target.get(name), dict):
            target[name] = {}
        target = target[name]
    target[leaf] = value


@dataclass
class Scope:
    """A variable scope. The root scope is the process instance; an activity gets a child scope."""

    variables: dict[str, Any] = field(default_factory=dict)
    parent: Scope | None = None

    def child(self) -> Scope:
        return Scope({}, self)

    def visible(self) -> dict[str, Any]:
        """Own variables plus everything above; an own variable covers one of the same name above."""
        return {**(self.parent.visible() if self.parent else {}), **self.variables}

    def propagate(self, name: str, value: Any) -> None:
        """Update the nearest scope that already holds the name; otherwise create it in the root scope."""
        scope: Scope = self
        while True:
            if name in scope.variables:
                scope.variables[name] = value
                return
            if scope.parent is None:
                scope.variables[name] = value
                return
            scope = scope.parent


def apply_input_mappings(parent: Scope, mappings: list[tuple[str, str]]) -> Scope:
    """Enter an activity: every mapping creates a local variable, in order, so a later source may read an earlier target."""
    local = parent.child()
    for source, target in mappings:
        set_path(local.variables, target, evaluate(source, local.visible()) if source else None)
    return local


def complete_job(task: Scope, result: dict[str, Any], output_mappings: list[tuple[str, str]] | None = None) -> None:
    """Complete a task whose scope is `task` with a job result.

    Without output mappings the whole result propagates, starting in the task's own scope (so a local variable of the
    same name catches it). With output mappings only the mapped variables are merged, into the parent scope.
    """
    if not output_mappings:
        for name, value in result.items():
            task.propagate(name, value)
        return
    scope = Scope(dict(result), task)  # result variables are local, and cover same-named variables
    mapped: dict[str, Any] = {}
    for source, target in output_mappings:
        if "." in target:
            raise FeelSubsetError(f"nested output target {target!r} is not modelled here")
        mapped[target] = evaluate(source, {**scope.visible(), **mapped}) if source else None
    for name, value in mapped.items():
        (task.parent or task).propagate(name, value)
