"""This file has a syntax error to exercise the tree-sitter fallback."""


def good_function(x: int) -> int:
    return x + 1


def broken_function(
    # missing closing paren and body — ast.parse will fail
    return 42
