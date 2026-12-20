from terminator.api.modules import module_schema


def test_group_share_existing_parameters_fit_the_browser_form():
    schema = module_schema("group_share")
    params = {param["key"]: param for param in schema["params"]}
    assert {key: param["type"] for key, param in params.items()} == {
        "unit_text": "string",
        "example_field": "string",
        "example_limit": "integer",
        "exclude": "array",
        "inner_size": "integer",
        "level1_field": "string",
        "outer_size": "integer",
        "theme_field": "string",
        "top_n": "integer",
        "top_share_n": "integer",
    }
    assert params["exclude"]["itemType"] == "string"
    assert all(not param["required"] for param in params.values())
    assert not schema["requires_llm"] and not schema["upstream_inputs"]
