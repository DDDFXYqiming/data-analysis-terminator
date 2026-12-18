"""Versioned, display-only complaint-rate evidence for a confirmed archive handoff."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel

from terminator.report_delivery_review import order_definition
from terminator.report_profile_handoff import LIVE_METRIC, literal


class EvidencePoint(BaseModel):
    month: str
    store: str = ''
    label: str
    source: Literal['current', 'archive']
    version: str
    retained_at: str = ''
    total: int | None
    cancelled: int | None
    valid: int
    complaints: int
    duplicate_rows: int | None = None
    source_rows: int | None = None
    excluded_rows: int | None = None

    @property
    def rate(self) -> str:
        return str((Decimal(100) * self.complaints / self.valid).quantize(
            Decimal('.01'), rounding=ROUND_HALF_UP)) if self.valid else ''


class EvidenceSnapshot(BaseModel):
    basis: str
    profile: str
    month: str
    points: list[EvidencePoint]


def store_id(store: str) -> str:
    return sha256(store.encode()).hexdigest()[:32]


def store_code_field(profile, parts, snap):
    """A locally approved identity field, not a name alias or client assertion."""
    from terminator.business_rule_subtable import stable_shop_fields

    if snap.owner != profile.name or 'store_name' not in snap.schema:
        return None
    declared = parts['data'].get('field_types', {})
    fields = [name for name in stable_shop_fields(profile.parent.parent / 'data', profile.name)
              if name != 'store_name' and snap.schema.get(name) in ('keyword', 'string', 'integer')
              and declared.get(name) == snap.schema[name]]
    return fields[0] if len(fields) == 1 else None


def _code_prefix(field):
    return 'archive-order-evidence/store/v1\x1f' + field + '\x1f'


def coded_store_id(field, code):
    # Prefix with an invalid UTF-8 byte so no legacy name can be the same hash input.
    return sha256(b"\xff" + (_code_prefix(field) + code).encode()).hexdigest()[:32]


def order_scope(parts, snap, month):
    """Same scope as the formal rate, allowing only its cancellation predicate to be removed."""
    from terminator.analysis.portable.query import primary_query
    data = parts['data']
    cancelled, complained = order_definition(parts, month)
    metric = next(m for m in parts['metrics']['metrics'] if m.get('id') == LIVE_METRIC)
    skip = {'field': 'order_status', 'op': 'ne', 'value': cancelled}
    # No data filters or metric rules may silently widen the reader's scope.
    without_cancelled = {**data, 'row_filters': [v for v in data.get('row_filters', []) if v != skip]}
    if metric.get('scope') or metric.get('filters') or metric.get('period'):
        raise ValueError('无法核对与该投诉率完全一致的明细范围')
    if not {'order_id','order_status','complaint_flag','order_date'} <= snap.schema.keys():
        raise ValueError('订单依据字段缺失')
    return primary_query({'data_profile': without_cancelled}), cancelled, complained


def _order_query(parts,snap,month,*,store_field=None):
    from terminator.analysis.portable.duckdb import scoped_filters
    bound, cancelled, complained = order_scope(parts,snap,month)
    names={key:f'c{i}' for i,key in enumerate(snap.schema)}
    filters, params=scoped_filters(bound,names)
    shop=f"coalesce(cast({names['store_name']} AS varchar),'')" if 'store_name' in names else "''"
    code = f"coalesce(cast({names[store_field]} AS varchar),'')" if store_field else shop
    label_column = f",{shop} AS shop_label" if store_field else ""
    predicate=' WHERE '+' AND '.join(filters) if filters else ''
    # An unknown/unstable code never becomes a partial name-based store.
    # No public code can bind to multiple labels within this frozen period.
    code_keys = """
        , coded_shops AS (
            SELECT shop, min(shop_label) AS label FROM source
            GROUP BY shop
            HAVING regexp_full_match(shop, '[A-Za-z0-9._-]{1,32}')
               AND count(DISTINCT shop_label)=1 AND min(shop_label)<>''
        )
    """ if store_field else ""
    identity,day,status,flag=(names[key] for key in ('order_id','order_date','order_status','complaint_flag'))
    return f"""
    WITH source AS MATERIALIZED (
        SELECT {identity} AS identity,{day} AS day,{code} AS shop{label_column},
               {status} = ? AS cancelled,{flag} = ? AS complain
        FROM records{predicate}
    ), orders AS MATERIALIZED (
        SELECT identity,min(day) AS day,min(shop) AS shop,
               bool_or(cancelled) AS cancelled,bool_and(cancelled) AS all_cancelled,
               bool_or(NOT cancelled AND complain) AS complaint,
               count(*) AS raw_rows,count(DISTINCT shop) AS shops
        FROM source GROUP BY identity
    ), ambiguous AS (
        SELECT DISTINCT source.shop FROM source JOIN orders USING(identity) WHERE orders.shops > 1
    ), checks AS (
        SELECT EXISTS(SELECT 1 FROM source
                         WHERE identity IS NULL OR identity='' OR day IS NULL OR strftime(day,'%Y-%m')<>?
                            OR cancelled IS NULL OR complain IS NULL) AS invalid,
               EXISTS(SELECT 1 FROM orders WHERE cancelled<>all_cancelled) AS mixed
    )
    {code_keys}
    """,[cancelled,complained,*params,month]


def _complete(invalid,mixed):
    if invalid:
        raise ValueError('统计范围缺少订单编号、状态、标记或当期日期，无法提供精确依据')
    if mixed:
        raise ValueError('同一订单同时被标为取消和有效，不能核实分母')


def _snapshot_query(snap, statement, params):
    from terminator.data.dataset import connect
    try:
        import duckdb
    except ImportError:
        raise ValueError('当前环境无法读取本地订单快照') from None
    try:
        with closing(connect(snap.path)) as conn:
            return conn.execute(statement,params).fetchall()
    except duckdb.IOException:
        # Keep raw engine errors, file paths and query text out of the response/logs.
        raise ValueError('此版订单快照暂时无法读取') from None


def current_points(parts,snap,month,subject,checkpoint=None,*,store_field=None):
    """DuckDB performs de-duplication; the summary endpoint never reads order identifiers."""
    query,params=_order_query(parts,snap,month,store_field=store_field)
    counts = "count(*) AS total,count(*) FILTER (WHERE cancelled),count(*) FILTER (WHERE NOT cancelled),count(*) FILTER (WHERE complaint),coalesce(sum(raw_rows-1),0)"
    label = "min(coded_shops.label)" if store_field else "min(orders.shop)"
    trusted = "JOIN coded_shops USING(shop)" if store_field else ""
    rows=_snapshot_query(snap,query+f"""
            , scopes AS (
                SELECT '' AS shop,'' AS label,{counts} FROM orders
                UNION ALL
                SELECT orders.shop,{label},{counts} FROM orders {trusted}
                    WHERE orders.shop<>'' AND shops=1 AND orders.shop NOT IN (SELECT shop FROM ambiguous)
                    GROUP BY orders.shop
            ) SELECT scopes.*,checks.* FROM scopes CROSS JOIN checks ORDER BY shop LIMIT 4097
        """,params)
    if checkpoint:
        checkpoint()
    if len(rows)>4096:
        raise ValueError('门店范围过多，无法完整核对')
    points=[]
    for shop, label, total, cancelled, valid, complaints, duplicate, invalid, mixed in rows:
        _complete(invalid,mixed)
        key = (coded_store_id(store_field,shop) if store_field else store_id(shop)) if shop else ''
        shown = f'{label} · 门店码 {shop}' if shop and store_field else label or '全区'
        points.append(EvidencePoint(month=month,store=key,label=shown,
                      source='current',version=str(snap.version),retained_at=snap.created,total=total,
                      cancelled=cancelled,valid=valid,complaints=complaints,duplicate_rows=duplicate))
    area=points[0]
    if subject is not None and (area.valid,area.complaints)!=(subject.current.total,subject.current.complaints):
        raise ValueError('可读依据与正式报告实际分子分母不一致')
    return points


def detail_page(parts,snap,month,store,scope,page,search,*,store_field=None):
    """Fetch only the current authorized page from the immutable orders."""
    query, params=_order_query(parts,snap,month,store_field=store_field)
    clauses=[]
    if store:
        if store_field:
            clauses.append("shop IN (SELECT shop FROM coded_shops) AND substr(sha256(from_hex('ff') || encode(? || shop)),1,32)=?")
            params.extend([_code_prefix(store_field), store])
        else:
            clauses.append("substr(sha256(shop),1,32)=?")
            params.append(store)
        clauses.append("shops=1 AND shop<>'' AND shop NOT IN (SELECT shop FROM ambiguous)")
    allowed={'complaints':'complaint','valid':'NOT cancelled','cancelled':'cancelled','all':'true'}
    clauses.append(allowed[scope])
    # Only per-store coded details use codes as identity. Area detail stays as
    # before; its grant is not repurposed to authorize any per-store scope.
    shop_label = ("(SELECT label FROM coded_shops WHERE coded_shops.shop=orders.shop)"
                  if store_field else "shop")
    if search:
        clauses.append(f"strpos(lower(identity),?)>0 OR (shops=1 AND strpos(lower({shop_label}),?)>0)")
        params.extend([search.lower(),search.lower()])
    filters=' AND '.join(f'({clause})' for clause in clauses)
    params.append((page-1)*20)
    result=_snapshot_query(snap,query+f"""
            , matching AS MATERIALIZED (
                SELECT identity,day,CASE WHEN shops=1 THEN coalesce({shop_label},'') ELSE '' END AS visible_shop,cancelled,complaint
                FROM orders WHERE {filters}
            ), counts AS (SELECT count(*) AS total FROM matching)
            SELECT counts.total,checks.invalid,checks.mixed,shown.* FROM counts CROSS JOIN checks LEFT JOIN (
                SELECT * FROM matching ORDER BY day,identity LIMIT 20 OFFSET ?
            ) shown ON true ORDER BY shown.day,shown.identity
        """,params)
    total,invalid,mixed,*_=result[0]
    _complete(invalid,mixed)
    return total,[(identity,day.isoformat()[:10],shop,cancelled,complaint)
                  for *_,identity,day,shop,cancelled,complaint in result if identity is not None]


def retained_points(periods):
    values = []
    for month, data in sorted(periods.items()):
        count = data['orders']
        raw, cancelled, dup, total = (data['input_rows'], data['cancelled_rows'],
                                      data['duplicate_valid_rows'], count['denominator'])
        # The old trial records input and cancelled ROWS, not distinct cancelled
        # orders. Preserve those units and never claim a full historical detail set.
        values.append(EvidencePoint(month=month, label='全区', source='archive', version='归档已确认汇总',
                                    retained_at=data.get('retained_at',''), total=None, cancelled=None,
                                    valid=total, complaints=count['numerator'], duplicate_rows=dup,
                                    source_rows=raw, excluded_rows=cancelled))
    return values


def display_line(point):
    num, den = f'{point.complaints:,}', f'{point.valid:,}'
    equation = f'{num} ÷ {den} = {point.rate}%' if point.rate else '无有效订单，投诉率不适用'
    if point.total is not None and point.cancelled is not None:
        if point.rate:
            equation = f'{num} ÷（{point.total:,} − {point.cancelled:,}）= {point.rate}%'
        tail = f'；有效订单 {den} 笔，排除取消订单 {point.cancelled:,} 笔'
        if point.duplicate_rows:
            tail += f'；合并同订单重复记录 {point.duplicate_rows:,} 条'
    elif point.source_rows is not None and point.excluded_rows is not None:
        deductions = f'{point.excluded_rows:,}' + (f' − {point.duplicate_rows:,}' if point.duplicate_rows else '')
        if point.rate and point.source_rows - point.excluded_rows - (point.duplicate_rows or 0) == point.valid:
            equation = f'{num} ÷（{point.source_rows:,} − {deductions}）= {point.rate}%'
        tail = f'；原始记录 {point.source_rows:,} 行，排除取消 {point.excluded_rows:,} 行'
        if point.duplicate_rows:
            tail += f'，合并有效订单重复记录 {point.duplicate_rows:,} 行'
    else:
        tail = '；归档仅留确认汇总，明细排除数未独立保存'
    if point.source == 'current':
        try:
            day = datetime.fromisoformat(point.retained_at).date().isoformat()
        except ValueError:
            day = ''
        label = f'本期已确认本地台账 · 数据第 {point.version} 版' + (f' · {day} 留存' if day else '')
    else:
        label = point.version
    return f'{point.month} {point.label}｜{label}：{equation}{tail}。'


def report_notes(snapshot):
    points = sorted(snapshot.points,key=lambda p:(p.month,p.store!='',p.label))
    return [display_line(p) for p in points] + ['按订单号去重；重复投诉只计一次，取消订单不进入分子或分母。']


def add_report_notes(parts, lines):
    key = 'archive_order_evidence_notes'
    report, render = parts['report'], parts['render']
    chapters = report['chapters']
    if any(ch.get('id') == key or any(sec.get('id') == key for sec in ch['sections']) for ch in chapters):
        raise ValueError('报告已有保留的口径章节标识，无法附加本版依据')
    section = {'id': key, 'title': '数据来源与口径', 'renderer': 'table_section', 'metrics': []}
    # Full reports place the notes last. A chapter-specific output still keeps
    # the methodology on that chapter's final section instead of silently losing it.
    per_chapter = {item.get('chapter_id') for group in (report.get('outputs') or {}).values() for item in group}
    chapters.append({'id': key, 'title': '数据来源与口径', 'sections': [section]})
    templates = render.setdefault('content_templates', {}).setdefault('sections', {})
    blocks = [{'type': 'text', 'text': literal(line)} for line in lines]
    templates[key] = {'blocks': blocks}
    for ch in chapters[:-1]:
        if ch.get('id') in per_chapter and ch['sections']:
            last = ch['sections'][-1]['id']
            templates.setdefault(last, {}).setdefault('blocks', []).extend([
                {'type': 'text', 'text': '**数据来源与口径**'}, *blocks,
            ])


def add_ledger_notes(path, lines):
    from openpyxl import load_workbook
    book = load_workbook(path)
    title = '报告数据来源与口径'
    if title in book.sheetnames:
        raise ValueError('已存在保留名称的口径工作表')
    sheet = book.create_sheet(title)
    sheet.column_dimensions['A'].width = 118
    from openpyxl.styles import Alignment
    for index, line in enumerate(['数据来源与口径', *lines], start=1):
        cell = sheet.cell(index, 1, line)
        cell.alignment = Alignment(wrap_text=True, vertical='center')
        sheet.row_dimensions[index].height = 34
    book.save(path)
