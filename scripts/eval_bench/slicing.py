"""切片归一化：把自由文本归到标准值，并把四套旧包的原生字段只读投影成切片值。

现场包 `env_profile.yaml` 的 `stack`、`hardware`、`scale` 是自由文本（`docs/spec/raw-case-bundle.md` 3.2），
登记时不强迫现场人员迁就枚举；到了按专题或局点切片、出分桶报表的阶段，再用本模块做确定性归一化。
同一输入每次得到同一个结果，归一化分两步：

1. 预处理：折叠多余空白、去首尾空白、转小写、剥离尾部版本号（`vllm-ascend 0.13` → `vllm-ascend`）。
2. 依次尝试：标准值精确匹配 → 别名表 → 有序正则规则（第一条命中即止；`1024 卡集群` 与 `1024p` 归到
   `large-cluster`）。

未命中任何规则的值不丢弃，记为 `unmapped:<原文>`（原文只折叠空白、保留大小写），分桶报表把它单列成
`unmapped_values`，维护者据此补别名或规则。标准值、别名表与正则规则都在 `VOCABULARIES` 一处，
补别名只改那里；构造时校验别名与规则的目标都在标准值里，写错立即报错。

四套旧包的只读映射（`PACK_SLICE_SOURCES`）只登记各包逐题清单里原生已有的键：`inference-v1` 的
`category`（清单 `summary.by_sleuth_category` 的逐题来源）与 `root_cause_axis`、`pr-lookup-v1` 的 `domain`、
`field-scene-v1` 的 `slice`、`expert-qa-v1` 的 `domain`。原生没有的键（如 `scale` 或局点标签）不补造；
投影函数只接收已读入的清单条目，不读文件，封存题一个字节不动。

本模块是纯库：没有文件、网络或子进程 I/O。读清单、跑运行器与出报表在 `eval_bench.suite`。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

UNMAPPED_PREFIX = "unmapped:"
_WS_RE = re.compile(r"\s+")
# 尾部版本号：前面有空白，形如 `0.13`、`8.1.rc1`、`2.1.0+cpu` 或 `v0.9.0rc1`；不带点的单个数字（`node 1`）不算。
_VERSION_TAIL_RE = re.compile(r"\s+(?:v\d+(?:\.[0-9a-z_+-]+)*|\d+(?:\.[0-9a-z_+-]+)+)$")


def preprocess(raw: Any) -> str:
    """第一步：折叠空白、去首尾、转小写、剥离尾部版本号。`None` 记空串。"""
    if raw is None:
        return ""
    text = _WS_RE.sub(" ", str(raw)).strip().lower()
    return _VERSION_TAIL_RE.sub("", text).strip()


def _original(raw: Any) -> str:
    """`unmapped:` 后面保留的原文：只折叠空白，不改大小写。"""
    if raw is None:
        return ""
    return _WS_RE.sub(" ", str(raw)).strip()


def is_unmapped(label: object) -> bool:
    return isinstance(label, str) and label.startswith(UNMAPPED_PREFIX)


@lru_cache(maxsize=None)
def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


@dataclass(frozen=True)
class Vocabulary:
    """一套切片字段的标准值、别名表与有序正则规则。

    `standard` 里的写法是报表里显示的标准值（保留原生大小写）；匹配一律在预处理后的小写文本上做。
    `aliases` 的键是预处理后的别名，值必须是 `standard` 之一；`rules` 是 `(正则, 标准值)`，按顺序取第一条
    `search` 命中的规则。构造时校验这些约束，别名或规则指向不存在的标准值直接抛 `ValueError`。
    """

    standard: tuple[str, ...]
    aliases: Mapping[str, str] = field(default_factory=dict)
    rules: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.standard:
            raise ValueError("Vocabulary.standard 不能为空")
        lowered = {s.lower() for s in self.standard}
        if len(lowered) != len(self.standard):
            raise ValueError(f"Vocabulary.standard 小写后有重复：{self.standard}")
        for alias, target in self.aliases.items():
            key = alias.strip().lower()
            if key != alias or not key:
                raise ValueError(f"别名 {alias!r} 要写成预处理后的形态（已折叠空白、转小写）")
            if target not in self.standard:
                raise ValueError(f"别名 {alias!r} 指向的不是标准值：{target!r}")
            if key in lowered:
                raise ValueError(f"别名 {alias!r} 与某个标准值的小写形态相同，多余")
        for pattern, target in self.rules:
            _compile(pattern)
            if target not in self.standard:
                raise ValueError(f"规则 {pattern!r} 指向的不是标准值：{target!r}")


def normalize(raw: Any, vocab: Vocabulary | str) -> str:
    """两步归一化：预处理后依次试标准值精确匹配、别名表、有序正则规则；都未命中记 `unmapped:<原文>`。"""
    if isinstance(vocab, str):
        vocab = VOCABULARIES[vocab]
    text = preprocess(raw)
    if text:
        for canonical in vocab.standard:
            if text == canonical.lower():
                return canonical
        alias_hit = vocab.aliases.get(text)
        if alias_hit is not None:
            return alias_hit
        for pattern, target in vocab.rules:
            if _compile(pattern).search(text):
                return target
    return UNMAPPED_PREFIX + _original(raw)


# ---------------------------------------------------------------------------
# 标准值、别名表与正则规则：补别名只改这里。
# 四套旧包的五套词表取自各包清单里现有的取值；stack / hardware / scale 三套是起点，
# 只登记 docs/spec/raw-case-bundle.md 3.2 举到的例子，等真实现场包多起来再按实际取值补。
# ---------------------------------------------------------------------------
VOCABULARIES: dict[str, Vocabulary] = {
    # inference-v1 `manifest.json` 的 `cases[].category`（清单 `summary.by_sleuth_category` 的逐题来源）。
    "sleuth_category": Vocabulary(standard=("interrupt", "precision", "performance")),
    # inference-v1 `cases[].root_cause_axis`。
    "root_cause_axis": Vocabulary(standard=("dist", "model", "ops", "pd", "runtime")),
    # pr-lookup-v1 `cases[].domain`。取值当前与 root_cause_axis 相同，但是两套包各自登记的字段，分开列。
    "pr_lookup_domain": Vocabulary(standard=("dist", "model", "ops", "pd", "runtime")),
    # expert-qa-v1 `<split>/tasks.json[]` 的 `domain`；标准值保留原生大小写。
    "expert_qa_domain": Vocabulary(
        standard=(
            "D1_tools_ops_profiling",
            "D2_deploy_config_versions",
            "D3_arch_mechanics",
            "D4_errors_hw_os_bmc",
            "D5_kernels_compiler_quant",
            "D6_real_issues_traps_triage",
        )
    ),
    # field-scene-v1 `cases[].slice`。
    "field_scene_slice": Vocabulary(standard=("log_noise", "midway_correction", "restricted_site")),
    # 现场包 env_profile.yaml 的 stack：尾部版本号在预处理里剥掉，所以 `vllm-ascend 0.13` 直接命中标准值。
    "stack": Vocabulary(
        standard=("vllm-ascend", "mindspeed-llm", "verl"),
        aliases={"vllm ascend": "vllm-ascend", "mindspeed llm": "mindspeed-llm"},
    ),
    # 现场包 env_profile.yaml 的 hardware。
    "hardware": Vocabulary(
        standard=("atlas-800t-a2", "910b"),
        aliases={"atlas 800t a2": "atlas-800t-a2", "800t a2": "atlas-800t-a2", "昇腾 910b": "910b"},
    ),
    # 现场包 env_profile.yaml 的 scale。方案只给了 `1024 卡集群` / `1024p` → `large-cluster` 一条，
    # 这里把 1024 的整倍数一并归入 large-cluster；`单机` 归 single-node；中间档位（如 `64 卡集群`）不预设，
    # 留给维护者按真实样本补规则。
    "scale": Vocabulary(
        standard=("single-node", "large-cluster"),
        aliases={"8 卡单机": "single-node"},
        rules=(
            (r"(?:^|\s)(?:1024|2048|4096)\s*(?:卡|p\b)", "large-cluster"),
            (r"单机", "single-node"),
        ),
    ),
}


@dataclass(frozen=True)
class PackSliceSource:
    """四套旧包里逐题切片字段的真实位置。`case_list` 是相对包目录的路径，`#` 后是清单里的键
    （没有 `#` 表示文件本身就是列表）；`{split}` 由调用方按实际 split 替换。"""

    case_list: str
    id_key: str
    fields: Mapping[str, str]
    vocabularies: Mapping[str, str]


# 只登记各包逐题清单里原生已有的键；原生没有的（scale、局点标签）不补造。
PACK_SLICE_SOURCES: dict[str, PackSliceSource] = {
    "inference-v1": PackSliceSource(
        case_list="manifest.json#cases",
        id_key="id",
        fields={"sleuth_category": "category", "root_cause_axis": "root_cause_axis"},
        vocabularies={"sleuth_category": "sleuth_category", "root_cause_axis": "root_cause_axis"},
    ),
    "pr-lookup-v1": PackSliceSource(
        case_list="manifest.json#cases",
        id_key="case_id",
        fields={"domain": "domain"},
        vocabularies={"domain": "pr_lookup_domain"},
    ),
    "field-scene-v1": PackSliceSource(
        case_list="manifest.json#cases",
        id_key="id",
        fields={"slice": "slice"},
        vocabularies={"slice": "field_scene_slice"},
    ),
    "expert-qa-v1": PackSliceSource(
        case_list="{split}/tasks.json",
        id_key="id",
        fields={"domain": "domain"},
        vocabularies={"domain": "expert_qa_domain"},
    ),
}


def case_list_path(dataset: str, split: str = "dev") -> tuple[str, str | None]:
    """返回 ``(相对包目录的路径, 清单里的键或 None)``，供调用方读入逐题清单。"""
    source = PACK_SLICE_SOURCES[dataset]
    path, _, key = source.case_list.partition("#")
    return path.replace("{split}", split), (key or None)


def slice_fields(dataset: str) -> tuple[str, ...]:
    """该包登记的切片字段名，顺序即清单里的登记顺序。"""
    return tuple(PACK_SLICE_SOURCES[dataset].fields)


def vocabulary_for(dataset: str, field_name: str) -> Vocabulary:
    return VOCABULARIES[PACK_SLICE_SOURCES[dataset].vocabularies[field_name]]


def project_pack_slices(dataset: str, entries: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """把一份逐题清单投影成 ``{题号: {切片字段: 原生值}}``。原生条目没有的键不写，不补造。"""
    source = PACK_SLICE_SOURCES[dataset]
    out: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        cid = entry.get(source.id_key)
        if cid is None:
            continue
        values: dict[str, Any] = {}
        for field_name, native_key in source.fields.items():
            if native_key in entry:
                values[field_name] = entry[native_key]
        out[str(cid)] = values
    return out


@dataclass
class SliceBuckets:
    """按一个切片字段分桶的结果：`buckets` 的键是标准值（按词表顺序），值是题号列表（按输入顺序）；
    `unmapped_values` 是去重排序后的未命中清单。"""

    field_name: str
    vocabulary: str
    buckets: dict[str, list[str]] = field(default_factory=dict)
    unmapped_values: list[str] = field(default_factory=list)


def group_by_slice(
    slices: Mapping[str, Mapping[str, Any]],
    field_name: str,
    vocab: Vocabulary | str,
) -> SliceBuckets:
    """把 ``{题号: {字段: 原生值}}`` 按一个字段归一化分桶；原生没有该字段的题记 ``unmapped:``。"""
    if isinstance(vocab, str):
        vocab_name = vocab
        vocab = VOCABULARIES[vocab]
    else:
        vocab_name = next((name for name, v in VOCABULARIES.items() if v is vocab), vocab.standard[0])
    ordered: dict[str, list[str]] = {canonical: [] for canonical in vocab.standard}
    unmapped: dict[str, list[str]] = {}
    for cid, values in slices.items():
        label = normalize(values.get(field_name), vocab)
        if is_unmapped(label):
            unmapped.setdefault(label, []).append(cid)
        else:
            ordered[label].append(cid)
    return SliceBuckets(
        field_name=field_name,
        vocabulary=vocab_name,
        buckets={label: cids for label, cids in ordered.items() if cids},
        unmapped_values=sorted(unmapped),
    )
