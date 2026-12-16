import json
import pytest
from terminator.analysis.metrics.standalone.source_cleaning import aliases, clean_rows
from terminator.api.cleaning_edit import prepare_cleaning_change

CLEAN=dict(id="clean",module="source_cleaning",clean_input="place",clean_column="标准地",clean_active=True)
DEP=dict(id="dep",module="result_projection",row_set="groupRows",key_column="标准地",value_column="count",
         inputs={"source":"clean"})


def test_order_keeps_original_spaces_and_distinct_numeric_and_text_zero():
    values=[" 华东 ","东部",None,"0",0," "]
    records=lambda:enumerate(({"place":v} for v in values),1)
    result=clean_rows(records(),"place","标准地",True,{"东部":"华东"},"待确认",200)
    assert [row["original"] for row in result["rows"]]==values
    assert [row["标准地"] for row in result["rows"]]==["华东","华东","待确认","0",0,""]
    assert (result["trimHits"],result["aliasHits"],result["fillHits"],result["changedRows"])==(2,1,1,4)
    untrimmed=clean_rows(records(),"place","标准地",False,{"东部":"华东"},"待确认",200)
    assert [row["标准地"] for row in untrimmed["rows"]]==[" 华东 ","华东","待确认","0",0," "]
    with pytest.raises(ValueError,match="别名重复"):
        aliases("东部 => 华东\n东部 => 华北")


def test_disable_or_rename_warns_on_downstream_reference_and_unknown_version():
    before=json.dumps(CLEAN)
    prepare_cleaning_change(CLEAN,[CLEAN,DEP],{},dict(CLEAN,clean_trim=False),before)
    with pytest.raises(ValueError,match="dep.*缺少"):
        prepare_cleaning_change(CLEAN,[CLEAN,DEP],{},dict(CLEAN,clean_active=False),before)
    with pytest.raises(ValueError,match="报告块或台账"):
        prepare_cleaning_change(CLEAN,[CLEAN],{"table":{"metric":"clean","columns":[{"key":"标准地"}]}},
                                dict(CLEAN,clean_column="新地"),before)
    with pytest.raises(ValueError,match="请重新加载"):
        prepare_cleaning_change(CLEAN,[CLEAN],{},CLEAN,"{}")
    prepare_cleaning_change(CLEAN,[CLEAN],{},dict(CLEAN,clean_active=False),before)
