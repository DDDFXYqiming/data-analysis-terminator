"""In-memory, one-conversation pointers to audited summaries, not user credentials."""
from collections import OrderedDict
from collections.abc import Callable
from secrets import token_hex
from threading import Lock
from time import monotonic

from fastapi import HTTPException

_lock=Lock()
_refs=OrderedDict()


def issue(profile: str, conversation: str, lookup: Callable[[], dict]) -> str:
    token=token_hex(24)
    expires=monotonic()+300
    with _lock:
        while _refs and next(iter(_refs.values()))[0] < monotonic():
            _refs.popitem(last=False)
        _refs[token]=(expires,profile,conversation,lookup)
        while len(_refs)>256:
            _refs.popitem(last=False)
    return token


def resolve(token: str, profile: str | None, conversation: str) -> dict:
    if not isinstance(token,str) or len(token)!=48:
        raise HTTPException(409,'数字依据引用已失效，未发送；请回到依据重新选取')
    with _lock:
        entry=_refs.get(token)
    if not entry or entry[0]<=monotonic() or entry[1:3]!=(profile,conversation):
        raise HTTPException(409,'数字依据引用已失效，未发送；请回到依据重新选取')
    try:
        return entry[3]()
    except (HTTPException,ValueError,OSError):
        raise HTTPException(409,'数字依据、期次或数据版本已改变，未发送；请重新选取') from None
