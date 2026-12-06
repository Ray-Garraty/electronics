from __future__ import annotations

import pytest

from harness.gates.sexpr import (
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    iter_lists,
    parse,
    scalar,
)


def test_parses_nested_lists_and_quoted_strings() -> None:
    node = parse('(kicad_sch (label "AIN0") (wire (pts (xy 1 2) (xy 3 4))))')
    assert head(node) == "kicad_sch"
    label = first_child(node, "label")
    assert label is not None
    assert scalar(label) == "AIN0"
    assert len(child_lists(node, "wire")) == 1


def test_parses_escaped_quotes_and_backslashes() -> None:
    node = parse(r'(property "Value" "a \"quoted\" \\ value")')
    assert scalar(node) == "Value"
    assert scalar(node, 2) == 'a "quoted" \\ value'


def test_iter_lists_walks_descendants() -> None:
    node = parse('(symbol (symbol "unit" (pin (number "1"))) (pin (number "2")))')
    numbers = [child_value(pin, "number") for pin in iter_lists(node, "pin")]
    assert numbers == ["1", "2"]


@pytest.mark.parametrize(
    "text",
    ["(a", "(a))", '"unterminated', "(a b", '("bad\\'],
)
def test_malformed_input_fails(text: str) -> None:
    with pytest.raises(SexprError):
        parse(text)
