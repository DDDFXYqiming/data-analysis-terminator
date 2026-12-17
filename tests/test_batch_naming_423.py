from terminator.api.batch_naming import names


def entry(role,oid,label,formats=None):
    return dict(roleId=role,objectId=oid,recipient=label,role=role,formats=formats or ["html"],problems=[])


def test_names_pair_stable_and_detect_duplicates_without_clobbering():
    a=entry("brief","east-shop","同名店")
    b=entry("brief","west-shop","同名店")
    names([a,b],"202612",{})
    assert [x["fileNames"][0]["name"] for x in (a,b)]==[
        "202612-brief-同名店-east-shop.html","202612-brief-同名店-west-shop.html"]
    names([a,b],"202612",{"brief":"{role}-{recipient}"})
    assert any("重名" in p for p in a["problems"]) and any("重名" in p for p in b["problems"])


def test_invalid_blank_long_and_confined_file_names():
    for bad in ("", "坏?名", "NUL", "月报.", "长"*70, "{other}"):
        a=entry("brief","e","店")
        names([a],"202612",{"brief":bad})
        assert a["problems"] and "fileNames" not in a
    a=entry("summary","head","总部",["docx","html"])
    names([a],"202612",{"summary":"{period}-{role}"})
    assert [x["name"] for x in a["fileNames"]]==["202612-summary.docx","202612-summary.html"]
