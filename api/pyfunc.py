"""Whether a ``py`` snippet defines the function corr_vars will call.

corr_vars executes the snippet and takes the function out of the resulting namespace **by the
name the variable was requested under**, then calls it as ``func(var=var, cohort=cohort)``
(``compile_snippet`` in ``corr_vars/concepts/compile.py``). So a snippet is only usable if it
has a top-level ``def`` named after the concept whose ``var`` and ``cohort`` can be passed by
keyword and whose other parameters, if any, are optional.

The editor used to enforce part of this by locking the ``def`` line, which also froze the
signature (no annotations) and whatever happened to be the last line. That lock is gone; this
check, run when a draft is saved and again when it is published, is what replaces it. It reads
the snippet with ``ast`` and never executes it.

Which names count is the caller's business (see ``routers/writes.py``): any active name of
the concept, so a snippet written under an alias is as valid as one written under the primary
name.
"""
from __future__ import annotations

import ast
from collections.abc import Iterable

# The keyword arguments corr_vars passes. Changing them is a change to every stored snippet.
PARAMS = ("var", "cohort")


def _signature_errors(fn: ast.FunctionDef) -> list[str]:
    """What stops ``fn(var=…, cohort=…)`` from being a valid call, one line per problem."""
    a = fn.args
    keywordable = {p.arg for p in a.args} | {p.arg for p in a.kwonlyargs}
    errors = [
        f"def {fn.name}(…) has no parameter `{p}` (corr_vars calls it as "
        f"{fn.name}(var=…, cohort=…))"
        for p in PARAMS
        if p not in keywordable
    ]
    if any(p.arg in PARAMS for p in a.posonlyargs):
        errors.append(
            f"def {fn.name}(…) makes `var`/`cohort` positional-only; corr_vars passes them by "
            "keyword"
        )

    # Defaults line up with the *end* of the positional parameters; kw-only ones carry a
    # per-parameter default (None = required).
    positional = a.posonlyargs + a.args
    required = [p.arg for p in positional[: len(positional) - len(a.defaults)]]
    required += [p.arg for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
    extra = [name for name in required if name not in PARAMS]
    if extra:
        errors.append(
            f"def {fn.name}(…) has required parameters besides var and cohort: "
            f"{', '.join(extra)} (give them defaults or remove them)"
        )
    return errors


def entry_point_errors(py: str | None, names: Iterable[str]) -> list[str]:
    """Why ``py`` would not work as the definition of a concept called any of ``names``.

    Empty when it would, and for a blank snippet: most types have no ``py`` at all, and that
    is not this check's to refuse.
    """
    if py is None or not py.strip():
        return []
    try:
        tree = ast.parse(py)
    except SyntaxError as exc:
        return [f"line {exc.lineno}: the snippet does not parse: {exc.msg}"]

    names = sorted(set(names))
    # Last definition wins, as it does when the module runs.
    defs: dict[str, ast.stmt] = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    matched = [defs[n] for n in names if n in defs]
    if not matched:
        expected = " or ".join(f"def {n}(var, cohort)" for n in names) or "a named function"
        found = ", ".join(sorted(defs)) or "none"
        return [
            (
                f"the snippet defines no top-level function named after the concept: expected "
                f"{expected} (top-level functions found: {found})"
            )
        ]

    errors: list[str] = []
    for fn in matched:
        if isinstance(fn, ast.AsyncFunctionDef):
            errors.append(f"{fn.name} is an `async def`; corr_vars calls it synchronously")
            continue
        errors.extend(_signature_errors(fn))
    return errors
