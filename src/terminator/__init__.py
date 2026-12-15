"""统一报告生成系统。

对外入口：

    import terminator
    terminator.profiles()
    terminator.open_profile("mock_cafe").analyze()

`import terminator` 本身只做两件事：定义版本号、注册惰性导出。
它不读配置、不连 ES、不建 LLM 客户端 —— 那些发生在真正调用
`analyze()` / `generate_report()` 的时候。
"""

__version__ = "1.6.135"

# 惰性导出：`from terminator import profiles` 第一次访问时才 import sdk。
#
# 为什么不在文件顶部直接 `from terminator.sdk import ...`：
# sdk 会连带拉起 config / agent_core / elasticsearch，
# 让「只想看看版本号」的用法付出几百毫秒和一堆副作用。
# PEP 562 的模块级 __getattr__ 就是为这个场景准备的。
_LAZY = {
    "TerminatorSDKError",
    "ProfileNotFoundError",
    "ProfileInvalidError",
    "AnalysisError",
    "ProfileInfo",
    "ReportJob",
    "Profile",
    "profiles",
    "open_profile",
}

__all__ = ["__version__", *sorted(_LAZY)]


def __getattr__(name: str):
    if name in _LAZY:
        from terminator import sdk

        return getattr(sdk, name)
    raise AttributeError(f"module 'terminator' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
