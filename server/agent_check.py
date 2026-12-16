import json

import requests

from server import reloader


DEFAULT_BASE_URL = 'https://api.deepseek.com'
DEFAULT_MODEL = 'deepseek-flash'
TOOL_NAME = 'get_project_status'
TOOL = {
    'type': 'function',
    'function': {
        'name': TOOL_NAME,
        'description': 'Read the registered RoundBreaker workspace routes.',
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
}


class AgentCheckError(Exception):
    pass


def provider_urls():
    urls = reloader.get_config().get('DSH_PROVIDER_BASE_URLS', (DEFAULT_BASE_URL,))
    return tuple(url.strip().rstrip('/') for url in urls if url.strip().startswith('https://'))


def valid_key(key):
    return 0 < len(key) <= 512 and key.isascii() and key.isprintable() and ' ' not in key


def validate_provider(base_url, model, allowed_urls):
    if not base_url.startswith('https://') or base_url not in allowed_urls:
        raise AgentCheckError('请填写已在服务端登记的 HTTPS Base URL。')
    if not model or len(model) > 128 or not model.isprintable():
        raise AgentCheckError('请输入提供方支持的模型名称。')


def request_project_status_tool(base_url, key, model, allowed_urls):
    base_url = base_url.strip().rstrip('/')
    validate_provider(base_url, model, allowed_urls)
    if not valid_key(key):
        raise AgentCheckError('请输入有效格式的模型 API Key。')

    payload = {
        'model': model,
        'max_tokens': 256,
        'messages': [{'role': 'user', 'content': 'Call get_project_status with no arguments.'}],
        'tools': [TOOL],
        'tool_choice': {'type': 'function', 'function': {'name': TOOL_NAME}},
    }
    if base_url in (DEFAULT_BASE_URL, f'{DEFAULT_BASE_URL}/v1'):
        payload['thinking'] = {'type': 'disabled'}

    try:
        response = requests.post(
            f'{base_url}/chat/completions',
            headers={'Authorization': f'Bearer {key}'},
            json=payload, timeout=(4, 20), allow_redirects=False,
        )
        if response.status_code in (401, 403):
            raise AgentCheckError('模型提供方拒绝了请求，请检查 API Key 和账号权限。')
        if response.status_code == 429:
            raise AgentCheckError('模型提供方限制了请求，请检查额度或稍后再试。')
        if response.status_code != 200:
            raise AgentCheckError('模型请求失败，请检查 Base URL、模型名和工具调用支持。')
        calls = response.json()['choices'][0]['message']['tool_calls']
        if not isinstance(calls, list) or len(calls) != 1:
            raise ValueError('Expected exactly one tool call')
        call = calls[0]
        function = call['function']
        if (call['type'] != 'function' or function['name'] != TOOL_NAME
                or json.loads(function['arguments']) != {}):
            raise ValueError('Unexpected tool call')
    except requests.Timeout:
        raise AgentCheckError('连接模型提供方超时，请稍后再试。') from None
    except requests.RequestException:
        raise AgentCheckError('无法连接模型提供方。') from None
    except (KeyError, IndexError, TypeError, ValueError):
        raise AgentCheckError('模型没有返回有效的项目状态工具调用。') from None
