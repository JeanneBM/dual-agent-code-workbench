import json
import httpx
import pytest
from workbench.providers import APIProvider, ProviderError, TURN_SCHEMA

TURN = {'message': 'answer', 'patch': None, 'findings': [], 'responses': [], 'verdict': 'none',
        'question_for_human': None, 'suggest_next': None}


def client(data, status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=data) if isinstance(data, dict) else httpx.Response(status, text=data)
    return httpx.Client(transport=httpx.MockTransport(handler))


def gpt_body(text, status='completed'):
    return {'status': status, 'usage': {'input_tokens': 11, 'output_tokens': 12},
            'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}


def claude_body(payload, stop='tool_use'):
    return {'stop_reason': stop, 'usage': {'input_tokens': 11, 'output_tokens': 12},
            'content': [{'type': 'tool_use', 'id': 't1', 'name': 'submit_turn', 'input': payload}]}


@pytest.mark.parametrize('name', ['GPT', 'Claude'])
def test_structured_turn_contract_and_usage(name):
    seen = []
    data = gpt_body(json.dumps(TURN)) if name == 'GPT' else claude_body(TURN)
    reply = APIProvider(name, 'selected-model', 'secret', client(data, seen=seen)).turn('system', 'table', 2000)
    assert reply.data == TURN and reply.input_tokens == 11
    body = json.loads(seen[0].content)
    assert body['model'] == 'selected-model' and 'secret' not in seen[0].content.decode()
    if name == 'GPT':
        assert body['store'] is False and body['max_output_tokens'] == 2000
        assert body['text']['format'] == {'type': 'json_schema', 'name': 'table_turn',
                                          'schema': TURN_SCHEMA, 'strict': True}
        assert seen[0].url.host == 'api.openai.com'
    else:
        assert body['max_tokens'] == 2000 and body['messages'][0]['content'] == 'table'
        assert body['tool_choice'] == {'type': 'tool', 'name': 'submit_turn'}
        assert body['tools'][0]['input_schema'] == TURN_SCHEMA
        assert seen[0].headers['anthropic-version'] == '2023-06-01'


def test_schema_is_strict_compatible():
    def walk(node):
        if node.get('type') == 'object':
            assert node['additionalProperties'] is False
            assert set(node['required']) == set(node['properties'])
            for child in node['properties'].values():
                walk(child)
        if 'items' in node:
            walk(node['items'])
    walk(TURN_SCHEMA)


@pytest.mark.parametrize('name,data', [('GPT', gpt_body('{}', status='incomplete')),
                                       ('Claude', claude_body({}, stop='max_tokens'))])
def test_truncation_never_passes(name, data):
    with pytest.raises(ProviderError, match='incomplete'):
        APIProvider(name, 'model', 'secret', client(data)).turn('s', 'p', 512)


@pytest.mark.parametrize('name,data', [
    ('GPT', {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'LEAK'}]}]}),
    ('GPT', gpt_body('LEAK not json')),
    ('GPT', gpt_body('[1, 2]')),
    ('Claude', {'stop_reason': 'refusal', 'content': [{'type': 'text', 'text': 'LEAK'}]}),
    ('Claude', claude_body('LEAK'))])
def test_refused_or_unstructured_replies_fail_safely(name, data):
    with pytest.raises(ProviderError) as error:
        APIProvider(name, 'model', 'secret', client(data)).turn('s', 'p', 512)
    assert 'LEAK' not in str(error.value)


def test_error_body_never_leaks_credentials():
    with pytest.raises(ProviderError) as error:
        APIProvider('GPT', 'model', 'secret', client('secret-sensitive-body', status=401)).turn('s', 'p', 512)
    assert 'secret' not in str(error.value)


def test_missing_config_fails_before_call():
    with pytest.raises(ValueError):
        APIProvider('GPT', '', '')
