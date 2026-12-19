"""Helpers for tests of the Day-N snapshot folders.

A snapshot is the work as of its day. When a shared tool grows after that day, its snapshot copy is no longer
byte-identical to tools/, and it should not be rewritten. What has to stay true is that the old copy still loads
and still gives the same answers as the current tool on what that day used it for.
"""

import importlib.util
import sys
from pathlib import Path

# Expressions of the slice the stand-in had on day 6, with variables, taken from the semantics listed in its docstring.
OLD_SLICE = [
    ("= a > 1 and b", {"a": 2, "b": True}),
    ("= a > 1 or b", {"a": 0, "b": None}),
    ("= if x = null then 1 else 2", {}),
    ("= c.d", {"c": {"d": 5}}),
    ("= c.d", {"c": 1}),
    ('= "a" + "b"', {}),
    ("= not(a)", {"a": False}),
    ("= x instance of number", {"x": 1}),
    ("= is defined(x)", {}),
    ("= get or else(x, 3)", {}),
    ("= 1 / 0", {}),
    ("= -5 + 2", {}),
    ("static text", {}),
]


def load_module(path: Path, name: str):
    """Load a file as a module without leaving a __pycache__ folder in a snapshot, and without keeping it imported."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up here while the file runs
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
        del sys.modules[name]
    return module


def assert_old_stand_in_still_agrees(snapshot: Path) -> None:
    """The snapshot's own feel_subset.py loads and answers the day 6 slice the way tools/feel_subset.py does."""
    from feel_subset import evaluate as current

    old = load_module(snapshot / "feel_subset.py", f"old_feel_{snapshot.name.replace('-', '_')}")
    for expression, variables in OLD_SLICE:
        assert old.evaluate(expression, dict(variables)) == current(expression, dict(variables)), (snapshot, expression)
