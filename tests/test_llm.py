from types import SimpleNamespace as NS

from src.llm import LLMClient


def gemini_client(configs):
    client = LLMClient.__new__(LLMClient)
    client.provider, client.usage = "gemini", {}

    def generate_content(model, contents, config):
        configs.append(config)
        return NS(text="{}", usage_metadata=None, candidates=[])

    client._client = NS(models=NS(generate_content=generate_content))
    return client


def test_complete_json_passes_schema_to_gemini():
    configs = []
    schema = {"type": "OBJECT", "properties": {"a": {"type": "STRING"}}, "required": ["a"]}
    client = gemini_client(configs)
    client.complete_json("m", "s", "p", schema=schema)
    client.complete_json("m", "s", "p")
    assert configs[0].response_schema is not None
    assert configs[1].response_schema is None
