"""Serve a ``py`` snippet under the name its concept was asked for.

A snippet is stored as it was written, so its function keeps the name it was authored under.
corr-vars, though, takes the function out of the snippet by the name it *requested* the
variable under (``namespace.get(var_name)`` in ``corr_vars/concepts/compile.py``). A concept
reached through an alias — or through a newer name after a rename — would serve
``def <old_name>(...)`` and fail there.

So the read renames, the stored row does not: versions, hashes and history stay exactly what
was published, and the rewrite is a property of the response. It is deliberately narrow:

* only a **top-level** ``def`` is renamed, and only one whose name is another of this concept's
  names in the taxonomy being read — a helper function is never touched;
* every reference to that name in the snippet (recursion, a helper passing it along) follows
  it, so the snippet means the same thing under the new name;
* the rewrite replaces those identifier occurrences in place and nothing else: comments,
  formatting and every other byte come back as stored. No ``ast.unparse``.

Anything it cannot do safely it does not do, and the snippet is served as stored: a snippet
that does not parse, a target that is not a Python identifier, a target the snippet already
uses, or an old name the snippet also binds some other way (a parameter, an assignment, an
import), where a blind rename could change what the code computes.
"""
from __future__ import annotations

import ast
import keyword
import re
from collections.abc import Iterable

# What ``ast`` counts as a line break. ``str.splitlines`` also splits on form feeds and other
# separators the tokenizer treats as plain whitespace, which would desynchronise line numbers.
_LINE_BREAK = re.compile(r"(\r\n|\r|\n)")


def _bound_names(tree: ast.AST) -> list[str]:
    """Every name the snippet binds anywhere, one entry per binding site."""
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            out.append(node.name)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            out.append(node.id)
        elif isinstance(node, ast.arg):
            out.append(node.arg)
        elif isinstance(node, ast.alias):
            out.append(node.asname or node.name.split(".")[0])
        elif isinstance(node, ast.Global | ast.Nonlocal):
            out.extend(node.names)
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            out.append(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            out.append(node.rest)
        elif isinstance(node, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple):
            out.append(node.name)
    return out


def _used_names(tree: ast.AST) -> set[str]:
    """Every identifier the snippet reads or binds (attributes and keywords aside)."""
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    return used | set(_bound_names(tree))


def rename_function(py: str | None, target: str | None, names: Iterable[str]) -> str | None:
    """``py`` with its top-level function renamed to ``target``, or ``py`` unchanged.

    ``names`` is every name the concept has in the taxonomy ``target`` was read through (the
    target itself included or not): the only functions eligible for the rename. Exactly one
    top-level ``def`` must carry one of them, and none may already be called ``target``.
    """
    if not py or not target or not target.isidentifier() or keyword.iskeyword(target):
        return py
    try:
        tree = ast.parse(py)
    except (SyntaxError, ValueError):
        return py

    top = [n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    if any(n.name == target for n in top):
        return py  # already served under the requested name
    eligible = set(names) - {target}
    candidates = [n for n in top if n.name in eligible]
    if len(candidates) != 1:
        return py  # nothing to rename, or no way to tell which function is meant
    fn = candidates[0]
    old = fn.name

    # The old name must be bound by this def and nothing else, and the new one must be free:
    # otherwise renaming could rebind something the snippet already relies on.
    if _bound_names(tree).count(old) != 1 or target in _used_names(tree):
        return py

    # (line, utf-8 byte column) of every occurrence to rewrite. `ast` positions are 1-based
    # lines and byte offsets, which is why the rewrite below works on encoded lines.
    spots: list[tuple[int, int]] = [
        (n.lineno, n.col_offset)
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id == old
    ]

    parts = _LINE_BREAK.split(py)
    # `parts` alternates line text and its break; line k (1-based) is parts[2 * (k - 1)].
    lines = [p.encode("utf-8") for p in parts[0::2]]

    # The def's own name has no node position: find it after the `def` keyword on its line.
    head = re.compile(rb"(?:async\s+)?def\s+(" + re.escape(old.encode("utf-8")) + rb")\b")
    m = head.match(lines[fn.lineno - 1], fn.col_offset)
    if m is None:
        return py  # a def split across a line continuation; not worth guessing
    spots.append((fn.lineno, m.start(1)))

    old_b, new_b = old.encode("utf-8"), target.encode("utf-8")
    # Right to left within a line, so earlier offsets stay valid as lengths change.
    for lineno, col in sorted(spots, reverse=True):
        line = lines[lineno - 1]
        if line[col : col + len(old_b)] != old_b:
            return py  # positions disagree with the text; serve what is stored
        lines[lineno - 1] = line[:col] + new_b + line[col + len(old_b) :]

    parts[0::2] = [ln.decode("utf-8") for ln in lines]
    return "".join(parts)
