"""可选的执行计量。缺测的字段保留为空，并报告覆盖量。"""

from dataclasses import asdict, dataclass, field
import math
import time

from .contract import LoopError

USAGE_FIELDS = ("tokens", "api_cost_usd", "elapsed_ms")


def read_usage(result: dict) -> dict:
    usage = result.get("usage", {})
    if not isinstance(usage, dict) or set(usage) - set(USAGE_FIELDS):
        raise LoopError("usage must contain only tokens, api_cost_usd or elapsed_ms")
    for name, value in usage.items():
        allowed = (int,) if name != "api_cost_usd" else (int, float)
        if type(value) not in allowed or value < 0 or (isinstance(value, float) and not math.isfinite(value)):
            raise LoopError(f"invalid usage value for {name}")
    return usage


@dataclass
class Measurements:
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    evaluation_rollouts: int = 0
    optimizer_calls: int = 0
    partial_history: bool = False
    totals: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)

    def record(self, action: dict, usage: dict) -> None:
        if action["kind"] == "evaluate":
            self.evaluation_rollouts += 1
        else:
            self.optimizer_calls += 1
        for name, value in usage.items():
            self.totals[name] = self.totals.get(name, 0) + value
            self.coverage[name] = self.coverage.get(name, 0) + 1

    def finish(self) -> None:
        if not self.finished:
            self.finished = time.time()

    def result(self) -> dict:
        return {
            "evaluation_rollouts": self.evaluation_rollouts,
            "optimizer_calls": self.optimizer_calls,
            **{name: self.totals.get(name) for name in USAGE_FIELDS},
            "usage_coverage": dict(self.coverage),
            "partial_history": self.partial_history,
            "wall_clock_ms": max(0, round(((self.finished or time.time()) - self.started) * 1000)),
        }

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Measurements":
        return cls(**data)
