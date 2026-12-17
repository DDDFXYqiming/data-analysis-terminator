"""Structural headings for current reports; archival artifacts are never read here."""

# Exact identities and titles of the originally shipped numbered sample chapters.
# The lookup is deliberately not a parser: arbitrary digit-prefixed author text is legal.
_LEGACY_CHAPTER = {('content', '三、玩法类型与时段'): '玩法类型与时段',
 ('content', '三、类别与时段'): '类别与时段',
 ('detail', '二、明细'): '明细',
 ('merge', '一、合并验收'): '合并验收',
 ('orgs', '二、分馆与人群'): '分馆与人群',
 ('orgs', '二、服务器与人群'): '服务器与人群',
 ('overview', '一、总量与趋势'): '总量与趋势',
 ('products', '三、品类与时段'): '品类与时段',
 ('quality', '四、服务与异常'): '服务与异常',
 ('quality', '四、服务质量'): '服务质量',
 ('stores', '二、门店经营'): '门店经营',
 ('summary', '一、摘要'): '摘要',
 ('summary', '一、概览'): '概览',
 ('width', '二、列宽验收'): '列宽验收'}
_LEGACY_SECTION = {('content', 'category', '3.1 玩法类型结构'): '玩法类型结构',
 ('content', 'category', '3.1 类别结构'): '类别结构',
 ('content', 'category_two', '3.2 二级子类'): '二级子类',
 ('content', 'category_two', '3.2 二级难度档'): '二级难度档',
 ('content', 'hours', '3.4 时段分布'): '时段分布',
 ('content', 'period', '3.5 时段品质'): '时段品质',
 ('content', 'top_hits', '3.3 玩法类型代表样本'): '玩法类型代表样本',
 ('content', 'top_hits', '3.3 类别代表样本'): '类别代表样本',
 ('detail', 'detail_sec', '2.1 两期分解与相关'): '两期分解与相关',
 ('detail', 'detail_sec', '2.1 漏斗与留存'): '漏斗与留存',
 ('detail', 'detail_sec', '2.1 逐层明细'): '逐层明细',
 ('detail', 'detail_sec', '2.1 逐店缺口'): '逐店缺口',
 ('merge', 'break', '1.3 小计断点'): '小计断点',
 ('merge', 'filtered', '1.2 筛掉第二行'): '筛掉第二行',
 ('merge', 'seq', '1.1 五行序列'): '五行序列',
 ('orgs', 'low_volume', '2.3 低活跃分馆'): '低活跃分馆',
 ('orgs', 'low_volume', '2.3 低活跃服务器'): '低活跃服务器',
 ('orgs', 'org_detail', '2.2 分馆×类别构成'): '分馆×类别构成',
 ('orgs', 'org_detail', '2.2 服务器×玩法类型构成'): '服务器×玩法类型构成',
 ('orgs', 'org_rank', '2.1 分馆排行'): '分馆排行',
 ('orgs', 'org_rank', '2.1 服务器排行'): '服务器排行',
 ('orgs', 'records', '2.4 明细样本'): '明细样本',
 ('overview', 'total', '1.1 借阅量总量概览'): '借阅量总量概览',
 ('overview', 'total', '1.1 在线人次总量概览'): '在线人次总量概览',
 ('overview', 'total', '1.1 总量概览'): '总量概览',
 ('overview', 'trend', '1.2 月度趋势'): '月度趋势',
 ('overview', 'trend_group', '1.3 分馆月度对比'): '分馆月度对比',
 ('overview', 'trend_group', '1.3 服务器月度对比'): '服务器月度对比',
 ('overview', 'trend_group', '1.3 门店月度对比'): '门店月度对比',
 ('products', 'category', '3.1 品类结构'): '品类结构',
 ('products', 'category_two', '3.2 二级品类'): '二级品类',
 ('products', 'hours', '3.4 时段分布'): '时段分布',
 ('products', 'period', '3.5 时段质量'): '时段质量',
 ('products', 'top_hits', '3.3 品类代表样本'): '品类代表样本',
 ('quality', 'anomaly', '4.5 异常预警'): '异常预警',
 ('quality', 'bad', '4.3 逾期类型'): '逾期类型',
 ('quality', 'bad', '4.3 问题类型'): '问题类型',
 ('quality', 'complaint', '4.3 投诉类型'): '投诉类型',
 ('quality', 'counts', '4.6 计数与清单'): '计数与清单',
 ('quality', 'duration', '4.1 借期（天）'): '借期（天）',
 ('quality', 'duration', '4.1 在线时长（分钟）'): '在线时长（分钟）',
 ('quality', 'history', '4.4 重复与历史'): '重复与历史',
 ('quality', 'satisf', '4.2 满意度'): '满意度',
 ('quality', 'wait', '4.1 等待时长'): '等待时长',
 ('stores', 'low_volume', '2.3 低量门店'): '低量门店',
 ('stores', 'store_detail', '2.2 门店品类构成'): '门店品类构成',
 ('stores', 'store_rank', '2.1 门店排行'): '门店排行',
 ('stores', 'store_records', '2.4 门店明细'): '门店明细',
 ('summary', 'summary_sec', '1.1 按同一结构比较'): '按同一结构比较',
 ('summary', 'summary_sec', '1.1 本期概览'): '本期概览',
 ('summary', 'summary_sec', '1.1 本期达成'): '本期达成',
 ('width', 'w12', '2.2 十二列锁定'): '十二列锁定',
 ('width', 'w6', '2.1 六列'): '六列'}

_DIGITS = "零一二三四五六七八九"


def chapter_prefix(number: int) -> str:
    if not number:
        return ""
    if number < 10:
        label = _DIGITS[number]
    elif number < 100:
        tens, ones = divmod(number, 10)
        label = ("" if tens == 1 else _DIGITS[tens]) + "十" + (_DIGITS[ones] if ones else "")
    else:
        label = str(number)
    return label + "、"


def section_prefix(chapter: int, position: int) -> str:
    return f"{chapter}.{position} " if chapter else ""


def heading_text(prefix: str, title: str) -> str:
    return (prefix + title).rstrip() if not title else prefix + title


def chapter_title(chapter_id: str, title: str, legacy: bool) -> tuple[str, str | None]:
    known = _LEGACY_CHAPTER.get((chapter_id, title)) if legacy else None
    return (known, title) if known is not None else (title, None)


def section_title(chapter_id: str, section_id: str, title: str, legacy: bool) -> tuple[str, str | None]:
    known = _LEGACY_SECTION.get((chapter_id, section_id, title)) if legacy else None
    return (known, title) if known is not None else (title, None)
