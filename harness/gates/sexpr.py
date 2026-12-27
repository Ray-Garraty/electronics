from __future__ import annotations

import re
from collections.abc import Iterator
from typing import TypeAlias

Node: TypeAlias = "str | tuple[Node, ...]"

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


class SexprError(Exception):
    """An S-expression file cannot be tokenized or parsed."""


class _Parser:
    def __init__(self, text: str) -> None:
        self._text = text
        self._pos = 0

    def parse(self) -> Node:
        self._skip_space()
        node = self._node()
        self._skip_space()
        if self._pos != len(self._text):
            raise SexprError(f"unexpected trailing data at offset {self._pos}")
        return node

    def _skip_space(self) -> None:
        while self._pos < len(self._text) and self._text[self._pos].isspace():
            self._pos += 1

    def _peek(self) -> str:
        if self._pos >= len(self._text):
            return ""
        return self._text[self._pos]

    def _expect(self, character: str) -> None:
        if self._peek() != character:
            raise SexprError(f"expected '{character}' at offset {self._pos}")
        self._pos += 1

    def _node(self) -> Node:
        self._skip_space()
        character = self._peek()
        if character == "(":
            return self._list()
        if character == '"':
            return self._string()
        return self._atom()

    def _list(self) -> tuple[Node, ...]:
        self._expect("(")
        items: list[Node] = []
        while True:
            self._skip_space()
            if self._peek() == ")":
                self._pos += 1
                return tuple(items)
            if self._pos >= len(self._text):
                raise SexprError("unterminated list")
            items.append(self._node())

    def _string(self) -> str:
        self._expect('"')
        characters: list[str] = []
        while self._pos < len(self._text):
            character = self._text[self._pos]
            self._pos += 1
            if character == '"':
                return "".join(characters)
            if character != "\\":
                characters.append(character)
                continue
            if self._pos >= len(self._text):
                raise SexprError("unterminated string escape")
            escaped = self._text[self._pos]
            self._pos += 1
            characters.append(_ESCAPES.get(escaped, escaped))
        raise SexprError("unterminated string")

    def _atom(self) -> str:
        start = self._pos
        while self._pos < len(self._text):
            character = self._text[self._pos]
            if character.isspace() or character in '()"':
                break
            self._pos += 1
        if self._pos == start:
            raise SexprError(f"unexpected character {self._text[self._pos]!r}")
        return self._text[start : self._pos]


def parse(text: str) -> Node:
    return _Parser(text).parse()


def head(node: Node) -> str | None:
    if isinstance(node, tuple) and node and isinstance(node[0], str):
        return node[0]
    return None


def child_lists(node: Node, name: str) -> tuple[tuple[Node, ...], ...]:
    if not isinstance(node, tuple):
        return ()
    return tuple(child for child in node[1:] if isinstance(child, tuple) and head(child) == name)


def first_child(node: Node, name: str) -> tuple[Node, ...] | None:
    children = child_lists(node, name)
    return children[0] if children else None


def hidden(node: Node) -> bool:
    """Return True when a sexpr node carries KiCad's ``hide`` flag.

    KiCad emits both the new ``(hide yes)`` list form and the legacy bare
    ``hide`` atom inside ``effects`` and ``pin_numbers`` nodes.
    """
    if not isinstance(node, tuple):
        return False
    for child in node[1:]:
        if child == "hide":
            return True
        if isinstance(child, tuple) and head(child) == "hide":
            value = scalar(child, 1)
            if value is None or value.lower() in {"yes", "true"}:
                return True
    return False


def scalar(node: Node, index: int = 1) -> str | None:
    if not isinstance(node, tuple) or len(node) <= index:
        return None
    value = node[index]
    return value if isinstance(value, str) else None


def child_value(node: Node, name: str) -> str | None:
    child = first_child(node, name)
    return scalar(child) if child is not None else None


def iter_lists(node: Node, name: str) -> Iterator[tuple[Node, ...]]:
    if not isinstance(node, tuple):
        return
    if head(node) == name:
        yield node
    for child in node[1:]:
        yield from iter_lists(child, name)


def sub_unit(name: str | None) -> int | None:
    match = re.search(r"_(\d+)_(\d+)$", name or "")
    return int(match.group(1)) if match else None


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
