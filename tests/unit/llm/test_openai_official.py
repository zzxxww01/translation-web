"""Official model integration, transport identity and selection regressions."""
import json
from pathlib import Path

import httpx
import pytest
from openai import OpenAI

from src.llm.config_loader import ConfigLoader
from src.llm.fallback_strategy import FallbackStrategy
from src.llm.provider_adapter import ProviderAdapter
from src.llm.errors import LLMConfigurationError, LLMUpstreamUnavailableError

MODEL = 'gpt-6.1-sol'
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def loader(monkeypatch):
    for name in ('OPENAI_API_KEY', 'GEMINI_API_KEY', 'VECTORENGINE_API_KEY', 'DEEPSEEK_API_KEY'):
        monkeypatch.setenv(name, 'test-not-a-secret')
    obj = ConfigLoader(str(ROOT / 'config/llm_providers.yaml'))
    monkeypatch.setattr('src.llm.provider_adapter.get_config_loader', lambda: obj)
    monkeypatch.setattr('src.llm.config_loader.get_config_loader', lambda: obj)
    from src.llm.provider_adapter import get_provider_adapter
    get_provider_adapter.cache_clear()
    yield obj
    get_provider_adapter.cache_clear()


def test_catalog_and_defaults(loader):
    from src.api.routers.models import _list_models_sync
    from src.core.model_config import ModelConfig
    config = loader.load()
    assert config.task_defaults == {
        'longform': 'gemini-4-hydrogen', 'post': 'gemini-4-neon',
        'post_optimize': 'gemini-4-neon', 'analysis': 'gemini-4-hydrogen',
        'title': 'gemini-4-hydrogen', 'metadata': 'gemini-4-hydrogen',
        'slack': 'gemini-4-neon', 'chat': 'gemini-4-neon',
    }
    official = config.providers['openai-official']
    assert official.type == 'openai' and official.relay is False
    assert official.api_keys[0].key == 'test-not-a-secret'
    assert not official.allow_cross_provider_fallback
    listed = _list_models_sync().providers
    assert {m.real_model for p in listed for m in p.models} == {'gemini-4-neon', 'gemini-4-hydrogen'}
    for filename in ('llm_providers.yaml', 'llm_providers.yaml.example'):
        cfg = ConfigLoader(str(ROOT / 'config' / filename)).load()
        assert cfg.task_fallbacks == {
            task: ['gemini-4-hydrogen', 'gpt-6.3-astra'] for task in ('post', 'post_optimize', 'slack', 'chat')
        } | {task: ['gemini-4-neon', 'gpt-6.3-astra'] for task in ('longform', 'title', 'analysis', 'metadata')}
        for alias in (MODEL, 'gpt-6.2-sol', 'gpt-6.3-astra'):
            plans = FallbackStrategy(cfg).build_attempt_plan(alias)
            assert plans and all(p.provider.provider_id == 'openai-official' and p.model.real_model == alias for p in plans)
    phases = ModelConfig(str(ROOT / 'config/translation_models.yaml'))
    assert set(phases.get_available_models()) == {'gemini-4-neon', 'gemini-4-hydrogen'}
    for phase in ('phase0_prescan','phase1_draft','phase2_refine','phase3_review'):
        assert phases.get_model_for_phase(phase, MODEL)['model'] == MODEL


def install_transport(monkeypatch, handler):
    def client(**kwargs):
        kwargs['http_client'].close()
        kwargs['http_client'] = httpx.Client(transport=httpx.MockTransport(handler))
        return OpenAI(**kwargs)
    monkeypatch.setattr('src.llm.openai_official.OpenAI', client)


def response(text='好的', model=MODEL, finish='stop'):
    return {'id':'chatcmpl-test', 'object':'chat.completion', 'created':0, 'model':model,
            'choices':[{'index':0,'message':{'role':'assistant','content':text},'finish_reason':finish}],
            'usage':{'prompt_tokens':2,'completion_tokens':2,'total_tokens':4}}


def test_real_factory_and_phase_transport(loader, monkeypatch):
    from src.llm.factory import create_llm_provider
    from src.llm.phase_provider import phase_provider
    calls = []
    def handler(req):
        calls.append(json.loads(req.content))
        assert str(req.url) == 'https://api.openai.com/v1/chat/completions'
        return httpx.Response(200, json=response())
    install_transport(monkeypatch, handler)
    provider = phase_provider(create_llm_provider(MODEL), {'temperature':0.3,'max_tokens':64,'timeout':10})
    metadata = {}
    assert provider.generate('只回复好的', response_format='json', result_metadata=metadata) == '好的'
    # json_object 模式下 OpenAI 要求消息里出现 "json"，否则 HTTP 400：缺了就补一句
    assert calls == [{'model':MODEL,'messages':[{'role':'user','content':'只回复好的\n\nRespond with a JSON object.'}],
                      'max_completion_tokens':64,'store':False,'response_format':{'type':'json_object'}}]
    calls.clear()
    assert provider.generate('只回复 JSON：好的', response_format='json') == '好的'
    assert calls[0]['messages'][0]['content'] == '只回复 JSON：好的'
    assert metadata['provider_used'] == 'openai-official'
    assert metadata['model_used'] == metadata['real_model_used'] == MODEL
    assert metadata['fallback_used'] is False


@pytest.mark.parametrize('status,count', [(400,1),(401,1),(429,2),(503,2)])
def test_error_does_not_switch_brand_or_leak_body(loader, monkeypatch, caplog, status, count):
    calls = []
    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(status,json={'error':{'message':'sk-proj-secret-body upstream timeout','type':'error','code':'error'}})
    install_transport(monkeypatch, handler)
    with pytest.raises((LLMConfigurationError, LLMUpstreamUnavailableError)) as exc:
        ProviderAdapter(MODEL).generate_with_fallback('hello',timeout=10)
    assert len(calls) == count
    assert all(url.startswith('https://api.openai.com/') for url in calls)
    assert 'sk-proj-secret-body' not in str(exc.value) + caplog.text


@pytest.mark.parametrize('payload', [response(''), response(model='another-model'), response(finish='length')])
def test_invalid_generation_is_not_success(loader, monkeypatch, payload):
    install_transport(monkeypatch, lambda req: httpx.Response(200,json=payload))
    metadata = {}
    with pytest.raises(Exception):
        ProviderAdapter(MODEL).generate_with_fallback('hello', result_metadata=metadata, timeout=10)
    assert not metadata


def test_missing_key_cannot_fallback(loader, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY')
    loader._config = None
    with pytest.raises(ValueError,match='No valid attempt plan'):
        ProviderAdapter(MODEL)


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_chatbot_web_search_uses_responses_api_and_returns_cited_sources(loader, monkeypatch, status):
    from src.llm.web_search import generate_with_web_search, supports_web_search
    calls = []
    def handler(req):
        calls.append((str(req.url), json.loads(req.content)))
        cite = {'type': 'url_citation', 'url': 'https://ft.com/a', 'title': 'FT', 'start_index': 0, 'end_index': 2}
        return httpx.Response(200, json={
            'id': 'resp_1', 'object': 'response', 'created_at': 0, 'model': 'gpt-6.3-astra', 'status': status,
            'output': [{'type': 'web_search_call', 'id': 'ws_1', 'status': 'completed', 'action': {'type': 'search', 'query': 'news'}},
                       {'type': 'message', 'id': 'msg_1', 'role': 'assistant', 'status': 'completed',
                        'content': [{'type': 'output_text', 'text': '新闻一', 'annotations': [cite, cite]}]}],
            'usage': {'input_tokens': 3, 'output_tokens': 2, 'total_tokens': 5,
                      'input_tokens_details': {'cached_tokens': 0}, 'output_tokens_details': {'reasoning_tokens': 0}},
            'parallel_tool_calls': True, 'tool_choice': 'auto', 'tools': []})
    install_transport(monkeypatch, handler)
    if status != 'completed':
        from src.llm.errors import LLMError
        with pytest.raises(LLMError, match="incomplete"):
            generate_with_web_search('有什么新闻', 'gpt-6.3-astra', 30)
        assert len(calls) == 1
        return
    assert generate_with_web_search('有什么新闻', 'gpt-6.3-astra', 30) == {
        'text': '新闻一', 'sources': [{'title': 'FT', 'url': 'https://ft.com/a'}]}
    url, body = calls[0]
    assert url == 'https://api.openai.com/v1/responses'
    assert body['tools'] == [{'type': 'web_search'}] and body['store'] is False and body['model'] == 'gpt-6.3-astra'
    # 中转模型没有搜索工具，也不为了搜索换成别的模型；不认识的别名不能搜
    assert supports_web_search('gpt-6.3-astra') and not supports_web_search('no-such-model')
    assert generate_with_web_search('hi', 'qwen-plus', 30) is None
