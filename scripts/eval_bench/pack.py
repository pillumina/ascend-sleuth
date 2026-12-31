"""按文件路径加载评测包自己的脚本，避免同名模块串包。

四套包里两套有 `score_objective.py`（inference-v1、pr-lookup-v1），三套有
`validate_dataset.py`（pr-lookup-v1、expert-qa-v1、field-scene-v1）。放在同一个进程里跑测试时，
普通 `import score_objective` 只会命中 `sys.path` 上最先出现的那一份。这里按文件路径加载，
并给模块一个带包名的唯一名字（如 `eval_bench_pack_pr-lookup-v1_score_objective`），
同名文件互不干扰。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def module_name(script_path: Path) -> str:
    script_path = Path(script_path).resolve()
    return f"eval_bench_pack_{script_path.parent.parent.name}_{script_path.stem}"


def load(script_path: Path) -> ModuleType:
    """按路径加载一个脚本模块；同名已加载过就直接返回。"""
    script_path = Path(script_path).resolve()
    key = module_name(script_path)
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, script_path)
    if spec is None or spec.loader is None:
        msg = f"Cannot load module from {script_path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


def load_sibling(name: str, caller_file: str) -> ModuleType:
    """给包内脚本用：加载与自己同目录的 `name.py`。"""
    return load(Path(caller_file).resolve().parent / f"{name}.py")
