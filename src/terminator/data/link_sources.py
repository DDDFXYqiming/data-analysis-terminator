"""One versioned local dictionary per profile, plus exact scoped read-only reconciliation."""
from __future__ import annotations

import csv
import hashlib
import io
import re
from contextlib import closing
from decimal import Decimal, localcontext
from pathlib import Path

from terminator.analysis.portable import AnalysisSpec, Measure
from terminator.analysis.portable.definition import NUMERIC, TEXT
from terminator.analysis.portable.duckdb import scoped_filters
from terminator.analysis.portable.query import bind
from terminator.data import dataset
from terminator.data.source import local

MAX_BYTES = 12 * 1024 * 1024
MAX_ROWS = 100_000
EXAMPLES = 100
UTF8 = "utf-8-sig"


def auxiliary_data(profile: Path, data: dict) -> dict:
    dataset.directory(profile, data)  # Validate main id and local engine; no file or directory is created.
    name = data["dataset_id"] + ":" + profile.name + ":auxiliary:1"
    return {"engine": "duckdb", "dataset_id": "ds_" + hashlib.sha256(name.encode()).hexdigest()[:32]}


def auxiliary_current(profile: Path, data: dict):
    found = dataset.versions(profile, auxiliary_data(profile, data))
    if found and found[0].owner != profile.name:
        raise ValueError("辅助字典不属于当前方案")
    return found[0] if found else None


def inventories(profile: Path, data: dict):
    if not local(data):
        raise ValueError("独立辅助字典仅用于本地 DuckDB 方案")
    primary = dataset.versions(profile, data)
    auxiliary = auxiliary_current(profile, data)

    def info(name, identifier, snap):
        return {"label": name, "datasetId": identifier, "fields": snap.schema if snap else {},
                "rowCount": snap.rows if snap else 0, "version": snap.version if snap else 0,
                "createdAt": snap.created if snap else None}
    return {"primary": info("主数据", data["dataset_id"], primary[0] if primary else None),
            "auxiliary": info("辅助字典", auxiliary_data(profile,data)["dataset_id"], auxiliary)}


def csv_rows(raw: bytes):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("请选择大小不超过 12 MiB 的非空 CSV")
    try:
        text = raw.decode(UTF8)
    except UnicodeDecodeError:
        try:
            text = raw.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise ValueError("无法识别编码，请另存为 UTF-8 CSV") from exc
    if "\x00" in text:
        raise ValueError("CSV 包含不支持的 NUL 字符")
    reader=csv.reader(io.StringIO(text,newline=""),strict=True)
    try:
        headers=[h.strip() for h in next(reader,[])]
        if not 1 <= len(headers) <= 64 or len(headers)!=len(set(headers)) or any(
            not k or len(k)>80 or re.search(r"[.\[\]\r\n\t]",k) or k in {"__proto__","prototype","constructor"} for k in headers
        ):
            raise ValueError("CSV 表头必须唯一、非空，最多 64 列，列名不能包含路径符号")
        rows=[]
        for row in reader:
            if not row:
                continue
            if len(rows)>=MAX_ROWS or any(len(v)>3000 for v in row):
                raise ValueError("辅助表最多 100,000 行，每格最多 3,000 字符")
            if len(row)!=len(headers):
                raise ValueError(f"CSV 第 {reader.line_num} 行列数与表头不一致")
            rows.append(dict(zip(headers,(v if v!="" else None for v in row),strict=True)))
    except csv.Error as exc:
        raise ValueError("CSV 格式不合规；请核对分隔符、引号与字段长度") from exc
    if not rows:
        raise ValueError("CSV 没有可用明细，未更新任何版本")
    return headers,rows


def publish_auxiliary(profile: Path, data: dict, raw: bytes, expected: int):
    cfg=auxiliary_data(profile,data)
    headers,rows=csv_rows(raw)
    old=auxiliary_current(profile,data)
    if old and expected!=old.version or not old and expected!=0:
        raise ValueError("辅助字典已经变更，请重新核对当前版本")
    missing=set(old.schema)-set(headers) if old else set()
    if missing:
        raise ValueError("缺少已有列，保留旧字典：" + "、".join(sorted(missing)))
    result=dataset.publish_rows(profile,cfg,dict.fromkeys(headers,"keyword"),
                                lambda: (len(rows),iter(rows)),replace=True,expected=expected)
    return result["dataset"]


def keys(raw, *, maximum=4):
    if isinstance(raw,str):
        seq=raw.replace("，",",").split(",")
    elif isinstance(raw,list):
        seq=raw
    else:
        seq=[]
    out=[k.strip() for k in seq if isinstance(k,str) and k.strip()]
    if not 1<=len(out)<=maximum or len(set(out))!=len(out):
        raise ValueError(f"请选择 1–{maximum} 个不重复的字段")
    return out


def check_columns(snapshot, selected):
    missing=set(selected)-snapshot.schema.keys()
    if missing:
        raise ValueError("所选版本没有这些列："+ "、".join(sorted(missing)))


def type_family(kind):
    if kind in TEXT:
        return "text"
    if kind in NUMERIC:
        return "number"
    return kind


def key_of(row, cols):
    values=tuple(row[k] for k in cols)
    if any(v is None or isinstance(v,str) and not v.strip() for v in values):
        return None
    return values


def decimal_value(raw):
    if type(raw) in (int,float,Decimal):
        return Decimal(str(raw))
    return None


def scalar(v):
    if isinstance(v,Decimal):
        return int(v) if v==v.to_integral_value() else float(v)
    return v if v is None or type(v) in (int,float,str,bool,list) else str(v)


def key_label(k):
    return " / ".join(str(v) for v in k)


def snapshot_rows(snap, cols, query=None):
    check_columns(snap, cols)
    names={k:f"c{i}" for i,k in enumerate(snap.schema)}
    conditions=[]
    params=[]
    if query:
        for k in set(query.fields) | set(cols):
            if k not in names or query.types[k]!=snap.schema[k]:
                raise ValueError(f"字段「{k}」不符合当前固定的数据版本")
        conditions,params=scoped_filters(query,names)
    selection=", ".join([*(names[k] for k in cols),"rowid"])
    where=" WHERE "+" AND ".join(conditions) if conditions else ""
    with closing(dataset.connect(snap.path)) as conn:
        cursor=conn.execute(f"SELECT {selection} FROM records{where} ORDER BY rowid LIMIT {MAX_ROWS+1}",params)
        read=0
        while batch:=cursor.fetchmany(4096):
            for *values,pos in batch:
                read+=1
                if read>MAX_ROWS:
                    raise ValueError(f"所选范围超过 {MAX_ROWS:,} 行，请缩小范围，不返还近似对账")
                yield pos+1,dict(zip(cols,values,strict=True))


def primary_query(context):
    return bind(AnalysisSpec(measures=[Measure(key="records",op="count")]),context)


def key_audit(records, fields, origin, rev=None):
    index={}
    complete=missing=0
    blanks=[]
    for pos,row in records:
        k=key_of(row,fields)
        if k is None:
            missing+=1
            if len(blanks)<EXAMPLES:
                blanks.append(dict(category="缺键",key=None,affected=1,positions=str(pos)))
            continue
        complete+=1
        state=index.setdefault(k,[0,[]])
        state[0]+=1
        if len(state[1])<4:
            state[1].append(pos)
    conflicts=[(key,count,positions) for key,(count,positions) in index.items() if count>1]
    details=[dict(category="重复键",key=key_label(k),affected=n,positions="、".join(map(str,pos)))
             for k,n,pos in conflicts[:EXAMPLES]]
    stats=dict(source=origin, version=rev, completeRows=complete, missingRows=missing,
               duplicateGroups=len(conflicts), duplicateRows=sum(n for _,n,_ in conflicts),
               uniqueKeys=len(index),status="需核对" if conflicts or missing else "通过")
    note=f"来源：{origin}；完整键按全量检查，复合键任一字段为空即缺键。行号按有效明细顺序计。只展示前 {EXAMPLES} 组和少量行号。"
    return stats,details+blanks[:max(0,EXAMPLES-len(details))],note


def _counter(rows, key, positions, amount=None):
    count, value, pos=rows.setdefault(key,[0,None,[]])
    rows[key][0]=count+1
    if amount is not None:
        rows[key][1]=(value or Decimal(0))+amount
    if len(pos)<4:
        pos.append(positions)


def source_reconcile(left, right, cfg, main_rev, aux_rev):
    left_keys, right_keys, right_columns=cfg["left"],cfg["right"],cfg["columns"]
    on_right={}
    dup={}
    aux_count=right_missing=0
    for pos,row in right:
        aux_count+=1
        k=key_of(row,right_keys)
        if k is None:
            right_missing+=1
            continue
        if k in on_right:
            count,positions=dup.setdefault(k,[1,[on_right[k][0]]])
            dup[k][0]=count+1
            if len(positions)<4:
                positions.append(pos)
        else:
            on_right[k]=(pos,row)
    receipt={"mainVersion":main_rev,"auxiliaryVersion":aux_rev}
    if dup:
        return {"status":"right_conflict","rows":[],"groupRows":[],"auditRows":[
            {"category":"字典重复键","key":key_label(k),"affected":n,"positions":"、".join(map(str,pos))}
            for k,(n,pos) in list(dup.items())[:EXAMPLES]],"rightDuplicateGroups":len(dup),**receipt,
            "truncatedRowSets":["auditRows"] if len(dup)>EXAMPLES else [],
            "scope":f"主表 v{main_rev}、辅助字典 v{aux_rev}；右键不唯一，已停止关联，未扩行或复用之前的结果。"}
    main_count=matched=empty=selected=visible_count=0
    main_amount=chosen_amount=matched_amount=None
    hits=set()
    orphan={}
    groups={}
    main_keys=set()
    rows=[]
    enabled=cfg.get("mode")!="inner"
    detail_label=cfg["prefix"]
    group_name=cfg.get("group")
    amount_name=cfg.get("amount")
    filter_name=cfg.get("filter")
    for pos,l in left:
        main_count+=1
        k=key_of(l,left_keys)
        amt=decimal_value(l.get(amount_name))
        if amt is not None:
            main_amount=(main_amount or Decimal(0))+amt
        item=on_right.get(k)
        if k is None:
            empty+=1
            _counter(orphan,("空键",None),pos,amt)
        else:
            main_keys.add(k)
            if not item:
                _counter(orphan,("主表孤立键",k),pos,amt)
        if item:
            matched+=1
            hits.add(k)
            if amt is not None:
                matched_amount=(matched_amount or Decimal(0))+amt
        if not enabled and not item:
            continue
        r=item[1] if item else {}
        if filter_name and r.get(filter_name)!=cfg["filterValue"]:
            continue
        selected+=1
        if amt is not None:
            chosen_amount=(chosen_amount or Decimal(0))+amt
        g=r.get(group_name) if group_name else "全部"
        _counter(groups,g,pos,amt)
        if len(rows)<cfg.get("limit",200):
            rows.append({**{name:scalar(value) for name,value in l.items()},
                         **{detail_label+name:scalar(r.get(name)) for name in right_columns},
                         "__lookup_status":"匹配" if item else "未匹配"})
            visible_count+=1
    for k,(pos,r) in on_right.items():
        if k not in hits:
            _counter(orphan,("未使用字典键",k),pos)
    with localcontext() as dec:
        dec.prec=50
        pct=Decimal(matched)*100/main_count if main_count else None
    note=f"主表 v{main_rev}、辅助字典 v{aux_rev}；匹配率以主表全量行数为分母（含空键），只看匹配结果也可核对排除行。"
    note+=f" 主表 {main_count} 行、{len(main_keys)} 个非空唯一键；匹配 {matched}/{main_count} 行；空键 {empty} 行、孤立键 {main_count-matched-empty} 行、未使用字典键 {len(on_right)-len(hits)} 个；结果 {selected} 行。"
    if chosen_amount is not None:
        note+=f" 结果金额 {format(chosen_amount,'f')}。"
    return dict(receipt, status="ok", scope=note, rows=rows,
                groupRows=[dict(group=g,rows=n,amount=scalar(v)) for g,(n,v,_) in sorted(groups.items(), key=lambda e:(e[0] is None,str(e[0])))],
                auditRows=[dict(category=kind,key=key_label(k) if k else None,affected=n,amount=scalar(v),positions="、".join(map(str,pos)))
                           for (kind,k),(n,v,pos) in list(orphan.items())[:EXAMPLES]],
                truncatedRowSets=(["rows"] if selected>visible_count else [])+(["auditRows"] if len(orphan)>EXAMPLES else []),
                auditGroups=len(orphan), mainRows=main_count, matchingRows=matched, emptyKeys=empty,
                orphanRows=main_count-matched-empty, unusedDictionaryKeys=len(on_right)-len(hits), dictionaryRows=aux_count,
                dictionaryEmptyKeys=right_missing, mainUniqueKeys=len(main_keys), matchingUniqueKeys=len(hits),
                matchingPct=scalar(pct), resultRows=selected, shownRows=visible_count, mainAmount=scalar(main_amount),
                resultAmount=scalar(chosen_amount), matchingAmount=scalar(matched_amount))
