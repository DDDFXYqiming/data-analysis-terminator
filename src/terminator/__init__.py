"""统一报告生成系统。

对外入口：

    import terminator
    terminator.profiles()
    terminator.open_profile("mock_cafe").analyze()

`import terminator` 本身只做两件事：定义版本号、注册惰性导出。
它不读配置、不连 ES、不建 LLM 客户端 —— 那些发生在真正调用
`analyze()` / `generate_report()` 的时候。
"""

__version__ = "1.6.190"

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
