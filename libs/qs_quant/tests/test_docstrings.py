"""C-NFR-08: every public function documents its formula and a reference.

The convention (Lane C guide §7: "documented with its formula and a reference in its
docstring"), made checkable:

* the formula is written as an equation, so the docstring holds an ``=`` that is not part
  of ``<=``, ``>=``, ``==`` or ``!=``;
* the reference is a paragraph that starts with ``Reference:`` or ``References:``.

The public API is every name in a public package's ``__all__`` plus every function defined
in a public module (no path segment starting with ``_``) whose name does not start with
``_``. A new public function without both parts fails this test.
"""

import importlib
import inspect
import pkgutil
import re
from collections.abc import Callable, Iterator
from types import ModuleType

import pytest

import qs_quant

EQUATION = re.compile(r"(?<![<>=!])=(?!=)")
REFERENCE = re.compile(r"^\s*References?:\s*\S", re.MULTILINE)


def _public_modules(package: ModuleType) -> Iterator[ModuleType]:
    yield package
    for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
        if not any(part.startswith("_") for part in info.name.split(".")):
            yield importlib.import_module(info.name)


def public_functions(package: ModuleType) -> dict[str, Callable[..., object]]:
    """Every public function of ``package`` by its qualified name."""
    found: dict[str, Callable[..., object]] = {}
    for module in _public_modules(package):
        exported = set(getattr(module, "__all__", []))
        for name, obj in vars(module).items():
            if not inspect.isfunction(obj) or name.startswith("_"):
                continue
            if obj.__module__ == module.__name__ or name in exported:
                found[f"{obj.__module__}.{obj.__name__}"] = obj
    return found


def convention_gaps(function: Callable[..., object]) -> list[str]:
    """What the docstring of ``function`` lacks: "formula", "reference", or nothing."""
    doc = inspect.getdoc(function) or ""
    gaps = []
    if not EQUATION.search(doc):
        gaps.append("formula")
    if not REFERENCE.search(doc):
        gaps.append("reference")
    return gaps


FUNCTIONS = public_functions(qs_quant)


def test_the_walk_finds_the_whole_public_api() -> None:
    # A walk that found nothing would pass vacuously; these are the guide's K5 and K6 names
    expected = {
        "fit_gbm",
        "fit_ou",
        "fit_merton",
        "log_returns",
        "total_return",
        "annualised_volatility",
        "sharpe",
        "max_drawdown",
        "turnover",
        "var_cvar",
    }
    assert expected <= {name.rsplit(".", 1)[1] for name in FUNCTIONS}


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_public_function_documents_formula_and_reference(name: str) -> None:
    assert convention_gaps(FUNCTIONS[name]) == [], f"{name} docstring lacks a formula/reference"


def _documented() -> None:
    """Sharpe ratio SR = mean(e) / std(e).

    Reference: Sharpe (1994).
    """


def _no_formula() -> None:
    """Drawdown, worst fall from a peak, max_{s<=t} V_s.

    Reference: Magdon-Ismail and Atiya (2004).
    """


def _no_reference() -> None:
    """Total return R = V_T / V_0 - 1, see Reference below."""


def test_the_check_tells_a_documented_function_from_an_undocumented_one() -> None:
    assert convention_gaps(_documented) == []
    # "<=" is not an equation, and the word "Reference" inside a sentence is not a reference
    assert convention_gaps(_no_formula) == ["formula"]
    assert convention_gaps(_no_reference) == ["reference"]
