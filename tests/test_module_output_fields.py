from __future__ import annotations

import ast
import inspect
import pathlib


from terminator.analysis.metrics._registry import get_metric_modules
from terminator.api.modules import (
    _DYNAMIC_OUTPUT_MODULES,
    _OUTPUT_FIELDS,
    get_output_fields,
    module_catalog,
    output_shape,
)

# 结果里每份都带的标识，不是数据字段
NOT_DATA = {"id"}


def _dict_keys(node: ast.AST) -> set[str]:
    """递归收集一个表达式里所有字典字面量的键。"""
    keys: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Dict):
            keys |= {
                k.value
                for k in sub.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
    return keys


def _normalize_keys(path: pathlib.Path) -> set[str]:
    """静态取一个模块产出的字段名。

    扫文件里**所有方法**，而不是只认 `normalize`：`classification_matrix` 的字段在
    方法体里直接构造，`trend_stats` 走 `_assemble()`，`topic_facts`
    走 `_build()`。只盯一个函数名会漏掉一半模块。

    覆盖三种写法：

    - `return {"a": ..., "b": ...}`
    - `result = {...}; result["c"] = ...; return result`
    - 字典值里再嵌字典
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keys: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Return) and sub.value is not None:
                keys |= _dict_keys(sub.value)
                if isinstance(sub.value, ast.Name):
                    target = sub.value.id
                    for assign in ast.walk(node):
                        # `result = {...}` 与 `result: dict[str, Any] = {...}` 都算
                        named = []
                        if isinstance(assign, ast.Assign):
                            named = [t.id for t in assign.targets if isinstance(t, ast.Name)]
                        elif isinstance(assign, ast.AnnAssign) and isinstance(assign.target, ast.Name):
                            named = [assign.target.id]
                        if target in named and assign.value is not None:
                            keys |= _dict_keys(assign.value)
            # `result["c"] = ...` 这种后补的键
            if isinstance(sub, ast.Assign):
                for target in sub.targets:
                    if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
                        if isinstance(target.slice.value, str):
                            keys.add(target.slice.value)
    return keys - NOT_DATA


def test_every_module_declares_a_shape():
    modules = get_metric_modules()
    assert len(modules) >= 45, f"模块数掉到 {len(modules)} 了，是不是删了模块？"

    for name in modules:
        assert output_shape(name) in {"declared", "dynamic", "undeclared"}, name

    shapes = {name: output_shape(name) for name in modules}
    undeclared = [n for n, s in shapes.items() if s == "undeclared"]
    # 未声明不是错误，但一个新模块悄悄进来时就该被发现
    assert not undeclared, f"这些模块没有输出字段声明，前端会显示「未声明」: {undeclared}"


def test_declared_modules_are_not_empty():
    for name, fields in _OUTPUT_FIELDS.items():
        if name in _DYNAMIC_OUTPUT_MODULES:
            continue
        assert fields, f"{name} 声明为 declared 却给了空表，应归入 dynamic"


def test_dynamic_modules_are_not_in_declared_mismatch():
    for name in _DYNAMIC_OUTPUT_MODULES:
        assert output_shape(name) == "dynamic"


def test_declared_fields_come_from_normalize():
    """声明必须能在模块源码里找到 —— 防止凭名字编字段。"""
    missing_from_source: list[tuple[str, str]] = []
    for name in _OUTPUT_FIELDS:
        if name in _DYNAMIC_OUTPUT_MODULES:
            continue
        module = get_metric_modules().get(name)
        if module is not None:
            path = pathlib.Path(inspect.getfile(type(module)))
        else:
            root = pathlib.Path(__file__).resolve().parents[1] / "src" / "terminator" / "analysis" / "metrics"
            path, = root.rglob(f"{name}.py")
        source_keys = _normalize_keys(path)
        for field in _OUTPUT_FIELDS[name]:
            if field not in source_keys:
                missing_from_source.append((name, field))
    assert not missing_from_source, (
        "这些声明字段在模块 normalize() 里找不到，可能是从名字猜的: "
        f"{missing_from_source}"
    )


def test_get_output_fields_distinguishes_undefined():
    assert get_output_fields("__not_a_module__") is None
    assert get_output_fields("count_total") == ["total"]
    assert get_output_fields("configurable_ranked_group") == []


def test_catalog_exposes_shape():
    catalog = module_catalog()
    assert len(catalog) == len(get_metric_modules())
    for item in catalog:
        assert item["output_shape"] in {"declared", "dynamic", "undeclared"}
        assert isinstance(item["output_fields"], list)
