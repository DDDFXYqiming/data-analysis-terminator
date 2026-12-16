"""Safe, deterministic file naming used by both the plan and the writer."""
from __future__ import annotations

from collections import defaultdict
import re
import unicodedata

TOKENS = frozenset({"period","role","recipient","recipientId","versionId"})
_DEFAULT = "{period}-{role}-{recipient}-{recipientId}"
_RESERVED = {"con","prn","aux","nul","clock$"} | {f"{p}{i}" for p in ("com","lpt") for i in range(1,10)}
_DENIED = re.compile(r"[<>:\"/\\|?*\x00-\x1f\x7f]")
_FIELD = re.compile(r"\{([A-Za-z]+)\}")


def names(entries, period, patterns):
    """Return exact file names and make collision blockers visible on every affected item."""
    seen=defaultdict(list)
    for entry in entries:
        role=entry["roleId"]
        raw=patterns.get(role,_DEFAULT)
        if not isinstance(raw,str) or not raw.strip() or len(raw)>120:
            entry["problems"].append("命名规则不能为空且不得超过 120 字")
            continue
        fields=_FIELD.findall(raw)
        rest=_FIELD.sub("",raw)
        if set(fields)-TOKENS or any(c in rest for c in "{}"):
            entry["problems"].append("命名规则只允许 {period}、{role}、{recipient}、{recipientId}、{versionId}")
            continue
        tokens={"period":period,"role":entry["role"],"recipient":entry["recipient"],
                "recipientId":entry["objectId"],"versionId":role}
        name=unicodedata.normalize("NFC",_FIELD.sub(lambda m:tokens[m.group(1)],raw))
        if (not name or name!=name.strip() or name.endswith(".") or name in {".",".."} or _DENIED.search(name) or
                len(name.encode("utf-8"))>160 or name.split(".")[0].casefold() in _RESERVED or
                any(unicodedata.category(c)=="Cf" for c in name)):
            entry["problems"].append("文件名无效：不能含路径、保留字符或系统保留名，且不得超过 160 字节")
            continue
        files=[{"name":name+"."+kind,"format":kind} for kind in entry["formats"]]
        entry["fileNames"]=files
        for f in files:
            seen[unicodedata.normalize("NFC",f["name"]).casefold()].append(entry)
    for matches in seen.values():
        if len(matches)>1:
            for entry in matches:
                msg="文件名重名，请在命名规则加入 {recipientId} 或 {versionId} 再确认"
                if msg not in entry["problems"]:
                    entry["problems"].append(msg)
