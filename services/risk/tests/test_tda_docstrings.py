"""C-NFR-08: every public function of domain/tda documents its formula and a reference.

The same convention as libs/qs_quant/tests/test_docstrings.py (Lane C guide §7): the
docstring holds an equation (an ``=`` not part of ``<=``, ``>=``, ``==`` or ``!=``) and a
paragraph that starts with ``Reference:`` or ``References:``. The check is repeated here
rather than imported, because a service's tests never import another project's tests.
"""

import importlib
import inspect
import pkgutil
import re
from collections.abc import Callable

import pytest

import qs_risk.domain.tda as tda

EQUATION = re.compile(r"(?<![<>=!])=(?!=)")
REFERENCE = re.compile(r"^\s*References?:\s*\S", re.MULTILINE)


def public_functions() -> dict[str, Callable[..., object]]:
    found: dict[str, Callable[..., object]] = {}
    for info in pkgutil.walk_packages(tda.__path__, f"{tda.__name__}."):
        if any(part.startswith("_") for part in info.name.split(".")):
            continue
        module = importlib.import_module(info.name)
        for name, obj in vars(module).items():
            if inspect.isfunction(obj) and not name.startswith("_"):
                if obj.__module__ == module.__name__:
                    found[f"{module.__name__}.{name}"] = obj
    return found


def convention_gaps(function: Callable[..., object]) -> list[str]:
    doc = inspect.getdoc(function) or ""
    gaps = []
    if not EQUATION.search(doc):
        gaps.append("formula")
    if not REFERENCE.search(doc):
        gaps.append("reference")
    return gaps


FUNCTIONS = public_functions()


def test_the_walk_finds_every_stage() -> None:
    expected = {
        "correlation_distance",
        "rips_diagrams",
        "betti_curve",
        "landscapes",
        "norms",
        "landscape_distance",
        "scores",
        "transitions",
    }
    assert expected <= {name.rsplit(".", 1)[1] for name in FUNCTIONS}


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_public_function_documents_formula_and_reference(name: str) -> None:
    assert convention_gaps(FUNCTIONS[name]) == [], f"{name} docstring lacks a formula/reference"


def _undocumented() -> None:
    """Betti number at each e, #{(b, d) : b <= e < d}, see the Reference section."""


def test_the_check_rejects_an_inequality_and_an_inline_reference() -> None:
    assert convention_gaps(_undocumented) == ["formula", "reference"]
