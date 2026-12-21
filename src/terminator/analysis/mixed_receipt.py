"""Lifecycle of one authorized, complete mixed ES report's statistics."""
from copy import deepcopy


class MixedReceipt:
    def __init__(self, store, key, *, observe, verify_key):
        self.store = store
        self.key = key
        self.observe = observe
        self.verify_key = verify_key
        self._verify_runtime = None
        self.plan = self.source = self.statistics = None
        self.reused = False
        self.note = ""

    def require_runtime(self, verify):
        self._verify_runtime = verify

    def load(self, plan):
        self.plan = plan
        self.source = self.observe()
        if not self.source:
            self.note = "当前 ES 可见版本或读取授权无法核实"
            return None
        if not self.store.mixed_report.is_file():
            self.note = "没有同方案已经正式出品的完整统计"
            return None
        result = self.store.load_mixed(self.key, plan, self.source)
        self.note = ("已有快照回执缺少完整指标或依赖" if result is not None
                     else "数据版本、授权、范围、口径或运行额度已变，或旧回执无法核实")
        return result

    def capture(self, results):
        if self.source:
            # Render-time overlays/attachments are not part of the frozen
            # observations and must not mutate the sealed result.
            self.statistics = deepcopy(results)

    def current(self):
        return (self.source and self.verify_key()
                and (self._verify_runtime is None or self._verify_runtime())
                and self.observe() == self.source)

    def check_reuse(self):
        if self.reused and not self.current():
            raise ValueError("生成期间 ES 来源、授权、统计口径或运行额度已变化；未发布复用结果，请重新核对运行")

    def publish(self):
        if self.statistics is not None:
            self.store.save_mixed(self.key, self.plan, self.source, self.statistics, self.current)
