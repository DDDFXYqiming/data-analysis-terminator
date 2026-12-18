"""Structural headings for current reports; archival artifacts are never read here."""

import re

# Exact identities and titles of the originally shipped numbered sample chapters.
# These anchors still identify exact bundled titles after an old profile was reordered.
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


_CN = {chapter_prefix(n)[:-1]: n for n in range(1, 100)}
_CHAPTER = re.compile(r"^([一二三四五六七八九十]+)、\s*(\S.*)$")
_SECTION_CN = re.compile(r"^(?:（([一二三四五六七八九十]+)）|\(([一二三四五六七八九十]+)\))\s*(\S.*)$")
_SECTION_DECIMAL = re.compile(r"^([1-9][0-9]{0,2})\.([1-9][0-9]{0,2})[ \t　]+(\S.*)$")
# A decimal followed by a unit is the headline's value, not an ordinal.
_DECIMAL_UNIT = re.compile(r"^(?:[万亿千百]?(?:元|吨|人次|件|笔|单|平方米)|小时|分钟|天|米|个百分点|%|％|℃|(?:GB|TB|MB)(?![A-Za-z]))")


def _cn_chapter(title: str) -> tuple[int, str] | None:
    match = _CHAPTER.fullmatch(title)
    if match and (number := _CN.get(match[1])):
        return number, match[2]
    return None


def legacy_titles(chapters: list[dict], marker: str | None) -> dict[tuple[str, ...], str]:
    """Infer legacy structural prefixes without treating isolated decimals as numbering.

    Explicit contemporary saves already store author text. The previous marker
    could also mark *unmigrated* text after a save, so require corroborating
    chapter and section conventions to revisit those older marked profiles.
    """
    if marker == "plain-v2":
        return {}
    old = marker != "plain-v1"
    titles: dict[tuple[str, ...], str] = {}
    position = 0
    for chapter in chapters:
        previous = chapter.get("number", 0)
        if previous <= 0:
            continue
        position += 1
        cid = chapter["id"]
        raw = chapter.get("title", "")
        ordinal = _cn_chapter(raw)
        chapter_candidate = ordinal[1] if ordinal and ordinal[0] in (previous, position) else None
        sections = chapter.get("sections", [])
        chinese: dict[tuple[str, ...], str] = {}
        decimals: dict[int, dict[tuple[str, ...], str]] = {}
        for number, section in enumerate(sections, 1):
            sid, title = section["id"], section.get("title", "")
            if old and (known := _LEGACY_SECTION.get((cid, sid, title))) is not None:
                titles[cid, sid] = known
            if (match := _SECTION_CN.fullmatch(title)) and _CN.get(match[1] or match[2]) == number:
                chinese[cid, sid] = match[3]
            if (match := _SECTION_DECIMAL.fullmatch(title)) and int(match[2]) == number:
                number_in_title = int(match[1])
                if number_in_title in (previous, position) and not _DECIMAL_UNIT.match(match[3]):
                    decimals.setdefault(number_in_title, {})[cid, sid] = match[3]

        # A coherent decimal series corroborates the heading convention; an
        # isolated “1.1 指标口径” or “1.1 万元收入” remains literal author text.
        decimal_series = [series for series in decimals.values() if len(series) >= 2]
        coherent = bool(chapter_candidate and (len(chinese) >= 2 or decimal_series))
        if old or coherent:
            chapter_title = _LEGACY_CHAPTER.get((cid, raw)) if old else None
            if (heading := chapter_title or chapter_candidate) is not None:
                titles[cid,] = heading
            for key, heading in chinese.items():
                titles.setdefault(key, heading)
            for series in decimal_series:
                for key, heading in series.items():
                    titles.setdefault(key, heading)
    return titles
