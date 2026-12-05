"""C-NFR-07: qs_quant holds no global state.

"No global state" is checked three ways, each of which a stateful change would break:

1. statically, no function can write shared state: no ``global`` or ``nonlocal``
   statement, no mutable default argument, no memoising cache decorator, and every
   dataclass is frozen;
2. at import, every module-level value is deeply immutable (numbers, strings, tuples and
   frozensets of them) or code (modules, functions, classes, type aliases, NumPy ufuncs);
3. at run time, every public function gives bit-identical output for the same input
   whether it is called first, again, or after other calls with other inputs, it leaves its
   input arrays untouched, and no module-level value changes across the calls.
"""

import ast
import dataclasses
import importlib
import inspect
import pickle
import pkgutil
import types
import typing
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

import qs_quant
from qs_quant.calibration import fit_gbm, fit_merton, fit_ou, log_returns
from qs_quant.metrics import (
    annualised_volatility,
    max_drawdown,
    sharpe,
    simple_returns,
    total_return,
    turnover,
    var_cvar,
)

SRC = Path(qs_quant.__file__).resolve().parent
IMMUTABLE_SCALARS = (int, float, complex, str, bytes, bool, type(None), range)
CACHES = {"cache", "lru_cache", "cached_property"}


def _modules() -> Iterator[types.ModuleType]:
    yield qs_quant
    for info in pkgutil.walk_packages(qs_quant.__path__, "qs_quant."):
        yield importlib.import_module(info.name)


def _sources() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


# 1. Static: nothing can write shared state


def _statefulness(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Global | ast.Nonlocal):
            found.append(f"line {node.lineno}: {type(node).__name__.lower()} {node.names}")
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            defaults = [*node.args.defaults, *(d for d in node.args.kw_defaults if d)]
            for default in defaults:
                if isinstance(default, ast.List | ast.Dict | ast.Set) or (
                    isinstance(default, ast.Call)
                    and isinstance(default.func, ast.Name)
                    and default.func.id in {"list", "dict", "set", "bytearray"}
                ):
                    found.append(f"line {node.lineno}: mutable default in {node.name}")
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(target, ast.Attribute):
                    name = target.attr
                else:
                    name = getattr(target, "id", "")
                if name in CACHES:
                    found.append(f"line {node.lineno}: {name} on {node.name}")
    return found


@pytest.mark.parametrize("path", _sources(), ids=lambda p: str(p.relative_to(SRC)))
def test_no_function_can_write_shared_state(path: Path) -> None:
    assert _statefulness(ast.parse(path.read_text(encoding="utf-8"))) == []


def test_the_static_check_catches_each_kind_of_state() -> None:
    stateful = """
import functools
COUNT = 0
def bump():
    global COUNT
    COUNT += 1
def remember(x, seen=[]):
    seen.append(x)
@functools.lru_cache
def cached(x):
    return x
"""
    found = _statefulness(ast.parse(stateful))
    assert len(found) == 3
    assert any("global" in f for f in found)
    assert any("mutable default" in f for f in found)
    assert any("lru_cache" in f for f in found)


def test_every_dataclass_is_frozen() -> None:
    classes = [
        obj
        for module in _modules()
        for obj in vars(module).values()
        if inspect.isclass(obj) and obj.__module__ == module.__name__
    ]
    data = [cls for cls in classes if dataclasses.is_dataclass(cls)]
    assert data, "FitResult at least is a dataclass"
    assert [cls.__name__ for cls in data if not cls.__dataclass_params__.frozen] == []  # type: ignore[attr-defined]


# 2. At import: module-level values are immutable or code


def _deeply_immutable(value: object) -> bool:
    if isinstance(value, IMMUTABLE_SCALARS):
        return True
    if isinstance(value, tuple | frozenset):
        return all(_deeply_immutable(item) for item in value)
    return False


def _is_code(value: object) -> bool:
    if isinstance(value, types.ModuleType | types.FunctionType | types.BuiltinFunctionType | type):
        return True
    if isinstance(value, np.ufunc):
        return True
    # Type aliases and typing constructs (Literal[...], X | Y, Callable[...], NDArray)
    return isinstance(value, types.UnionType | types.GenericAlias | typing.TypeAliasType) or (
        type(value).__module__ == "typing"
    )


def mutable_globals(module: types.ModuleType) -> list[str]:
    """The module-level names of ``module`` bound to something that can change."""
    return [
        f"{module.__name__}.{name}: {type(value).__name__}"
        for name, value in vars(module).items()
        if not (name.startswith("__") and name.endswith("__"))
        and not _is_code(value)
        and not _deeply_immutable(value)
    ]


@pytest.mark.parametrize("module", list(_modules()), ids=lambda m: m.__name__)
def test_module_level_values_are_immutable(module: types.ModuleType) -> None:
    assert mutable_globals(module) == []


def test_the_import_check_catches_a_mutable_module_value() -> None:
    fake = types.ModuleType("fake")
    fake.LIMITS = (1, 2)  # type: ignore[attr-defined]
    fake.CODES = frozenset({"a"})  # type: ignore[attr-defined]
    assert mutable_globals(fake) == []
    fake.SEEN = []  # type: ignore[attr-defined]
    fake.GRID = np.zeros(3)  # type: ignore[attr-defined]
    fake.NESTED = ([],)  # type: ignore[attr-defined]
    assert mutable_globals(fake) == ["fake.SEEN: list", "fake.GRID: ndarray", "fake.NESTED: tuple"]


# 3. At run time: repeated and interleaved calls are pure


def _prices(seed: int, n: int) -> NDArray[np.float64]:
    rng = np.random.default_rng(seed)
    return 100.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, n)))


def _ou_log_prices(seed: int, n: int) -> NDArray[np.float64]:
    rng = np.random.default_rng(seed)
    x = np.empty(n)
    x[0] = 4.6
    for t in range(1, n):
        x[t] = x[t - 1] + 0.05 * (4.6 - x[t - 1]) + rng.normal(0.0, 0.01)
    return x


def _calls(seed: int) -> dict[str, tuple[Callable[..., object], tuple[NDArray[np.float64], ...]]]:
    values = _prices(seed, 600)
    returns = np.diff(values) / values[:-1]
    fills = np.random.default_rng(seed + 1).normal(0.0, 1000.0, 40)
    return {
        "log_returns": (log_returns, (values,)),
        "fit_gbm": (fit_gbm, (np.diff(np.log(values)),)),
        "fit_ou": (fit_ou, (_ou_log_prices(seed, 600),)),
        "fit_merton": (lambda r: fit_merton(r, n_starts=1), (np.diff(np.log(values)),)),
        "simple_returns": (simple_returns, (values,)),
        "total_return": (total_return, (values,)),
        "annualised_volatility": (annualised_volatility, (returns,)),
        "sharpe": (sharpe, (returns,)),
        "max_drawdown": (max_drawdown, (values,)),
        "turnover": (turnover, (fills, values)),
        "var_cvar": (var_cvar, (returns,)),
    }


def _state() -> bytes:
    snapshot = {
        f"{module.__name__}.{name}": value
        for module in _modules()
        for name, value in vars(module).items()
        if not name.startswith("__") and _deeply_immutable(value)
    }
    return pickle.dumps(sorted(snapshot.items()))


def getattr_any(name: str) -> object:
    for package in (qs_quant.calibration, qs_quant.metrics):
        if hasattr(package, name):
            return getattr(package, name)
    raise AttributeError(name)


def test_every_public_function_is_covered_by_the_run_time_check() -> None:
    public = set(qs_quant.calibration.__all__) | set(qs_quant.metrics.__all__)
    functions = {name for name in public if inspect.isfunction(getattr_any(name))}
    # refusal_code reads a FitResult, so it is exercised through the fits' results
    assert functions - {"refusal_code"} == set(_calls(0))


@pytest.mark.parametrize("name", sorted(_calls(0)))
def test_repeated_and_interleaved_calls_give_identical_output(name: str) -> None:
    state_before = _state()
    function, args = _calls(7)[name]
    copies = [a.copy() for a in args]
    first = pickle.dumps(function(*args))
    again = pickle.dumps(function(*args))

    # Every other function, on other data, in between
    for other, (g, other_args) in _calls(11).items():
        if other != name:
            g(*other_args)

    after = pickle.dumps(function(*args))
    assert first == again == after, f"{name} output depends on earlier calls"
    for original, copy in zip(args, copies, strict=True):
        np.testing.assert_array_equal(original, copy, err_msg=f"{name} changed its input")
    assert _state() == state_before
