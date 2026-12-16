import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from server import agent_check, app, fofa_inventory, reloader, tool_settings


class ToolSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, 'instance_path', directory))
        self.enterContext(patch.dict(os.environ, FOFA_API_KEY=''))
        self.urls = [agent_check.DEFAULT_BASE_URL, 'https://model.example.invalid/v1']
        self.enterContext(patch.object(reloader, 'get_config', return_value={
            'SERVER_PASSWORD': 'test', 'ENABLE_API_AUTH': False,
            'DSH_PROVIDER_BASE_URLS': self.urls,
        }))
        self.http = self.enterContext(patch('requests.sessions.Session.request'))
        self.http.return_value.status_code = 200
        self.client = app.test_client()
        self.auth = ('user', 'test')
        self.root = Path(directory) / 'tool-settings'

    def post(self, path='/settings', **data):
        return self.client.post(path, data=data, auth=self.auth, headers={'Origin': 'http://localhost'})

    def test_auth_and_origin(self):
        for path in ('/settings', '/agent-check'):
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.post(path).status_code, 401)
            for headers in ({}, {'Origin': 'https://example.invalid', 'Sec-Fetch-Site': 'same-origin'}):
                response = self.client.post(path, headers=headers, auth=self.auth)
                self.assertEqual(response.status_code, 403)
        self.assertFalse(self.root.exists())
        self.http.assert_not_called()

    def test_private_storage_and_no_key_in_responses(self):
        self.assertIn('href="/settings"', self.client.get('/', auth=self.auth).text)
        keys = {'agent_key': 'test-agent-secret', 'fofa_key': 'test-fofa-secret'}
        response = self.post(**keys)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(tool_settings.load().agent_key, keys['agent_key'])
        self.assertEqual(tool_settings.load().fofa_key, keys['fofa_key'])
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        for path in self.root.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            for secret in keys.values():
                self.assertNotIn(secret.encode(), path.read_bytes())
        for path in (response.location, '/agent-check', '/api/get_config'):
            page = self.client.get(path, auth=self.auth)
            self.assertEqual(page.status_code, 200)
            if path != '/api/get_config':
                self.assertTrue(page.cache_control.no_store)
            for secret in keys.values():
                self.assertNotIn(secret, page.text)
        self.http.assert_not_called()

    def test_invalid_input_is_atomic(self):
        self.post(agent_key='original', fofa_key='keep')
        old = tool_settings.load()
        for data in (
            {'base_url': 'https://unlisted.invalid', 'agent_key': 'do-not-echo'},
            {'model': 'x' * 129},
            {'agent_key': 'two words'},
            {'fofa_key': 'x' * 513},
            {'clear_agent_key': '1', 'agent_key': 'do-not-echo'},
            {'clear_fofa_key': '1', 'fofa_key': 'do-not-echo'},
        ):
            response = self.post(**data)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn('do-not-echo', response.text)
            self.assertEqual(tool_settings.load(), old)

    def test_connection_buttons_require_auth_and_same_origin(self):
        page = self.client.get('/settings', auth=self.auth)
        self.assertNotIn('href="/agent-check"', page.text)
        for tool in ('agent', 'fofa'):
            path = '/settings/test/' + tool
            self.assertIn('data-test-url="' + path + '"', page.text)
            self.assertEqual(self.client.post(path).status_code, 401)
            self.assertEqual(self.client.post(path, auth=self.auth).status_code, 403)
            self.assertEqual(self.post(path).status_code, 400)
        self.http.assert_not_called()

    def test_agent_connection_does_not_change_settings(self):
        self.post(agent_key='original')
        path = '/settings/test/agent'
        self.assertFalse(self.post(path, base_url=self.urls[1]).json['ok'])
        self.http.assert_not_called()
        self.http.return_value.json.return_value = {'choices': [{'message': {'tool_calls': [
            {'type': 'function', 'function': {'name': agent_check.TOOL_NAME, 'arguments': '{}'}}
        ]}}]}
        for key in ('', 'temporary'):
            response = self.post(path, agent_key=key, model='test-model')
            self.assertTrue(response.json['ok'])
            self.assertIn('elapsed_ms', response.json)
            self.assertEqual(self.http.call_args.kwargs['headers']['Authorization'], 'Bearer ' + (key or 'original'))
        self.assertEqual(tool_settings.load().agent_key, 'original')
        self.assertNotEqual(tool_settings.load().model, 'test-model')

    def test_first_agent_setup_saves_only_on_success(self):
        self.post(fofa_key='keep')
        data = dict(save_agent='1', agent_key='temporary', fofa_key='ignore', model='demo')
        path = '/settings/test/agent'
        self.http.return_value.status_code = 401
        self.assertFalse(self.post(path, **data).json['ok'])
        self.assertFalse(tool_settings.load().agent_key)
        self.http.return_value.status_code = 200
        self.http.return_value.json.return_value = {'choices': [{'message': {'tool_calls': [
            {'type': 'function', 'function': {'name': agent_check.TOOL_NAME, 'arguments': '{}'}}
        ]}}]}
        self.assertTrue(self.post(path, **data).json['ok'])
        saved = tool_settings.load()
        self.assertEqual((saved.agent_key, saved.model, saved.fofa_key), ('temporary', 'demo', 'keep'))
        page = self.client.get('/settings', auth=self.auth).text
        self.assertIn('已配置', page.split('id="agent-title"')[1].split('</section>')[0])
        self.assertNotIn('temporary', page)

    def test_fofa_connection_only_reads_account(self):
        path = '/settings/test/fofa'
        self.http.return_value.json.return_value = {'error': False, 'email': 'private@example.invalid'}
        os.environ['FOFA_API_KEY'] = 'server-key'
        for key in ('', 'temporary'):
            response = self.post(path, fofa_key=key)
            self.assertTrue(response.json['ok'])
            self.assertNotIn('private', response.text)
            kwargs = self.http.call_args.kwargs
            self.assertEqual(kwargs['url'], 'https://fofa.info/api/v1/info/my')
            self.assertEqual(kwargs['params'], {'key': key or 'server-key'})
            self.assertFalse(kwargs['allow_redirects'])
        self.assertFalse(self.root.exists())

    def test_connection_errors_do_not_expose_secrets(self):
        self.post(agent_key='secret', fofa_key='secret')
        for tool in ('agent', 'fofa'):
            path = '/settings/test/' + tool
            self.http.side_effect = None
            self.http.return_value.json.return_value = {'error': True, 'errmsg': 'secret'}
            for error in (None, requests.Timeout('secret'), requests.ConnectionError('secret')):
                self.http.side_effect = error
                response = self.post(path)
                self.assertFalse(response.json['ok'])
                self.assertNotIn('secret', response.text)
                self.assertTrue(response.cache_control.no_store)

    def test_agent_uses_saved_settings_and_allows_a_temporary_key(self):
        self.http.return_value.json.return_value = {'choices': [{'message': {'tool_calls': [
            {'type': 'function', 'function': {'name': agent_check.TOOL_NAME, 'arguments': '{}'}}
        ]}}]}
        self.post(base_url=self.urls[1], model='example-model', agent_key='saved')
        for override, expected in (('', 'saved'), ('temporary', 'temporary')):
            response = self.post('/agent-check', api_key=override)
            self.assertIn('项目状态工具调用成功', response.text)
            kwargs = self.http.call_args.kwargs
            self.assertEqual(kwargs['url'], self.urls[1] + '/chat/completions')
            self.assertEqual(kwargs['json']['model'], 'example-model')
            self.assertEqual(kwargs['headers']['Authorization'], 'Bearer ' + expected)
        self.assertEqual(tool_settings.load().agent_key, 'saved')

    def test_agent_does_not_forward_a_key_to_a_different_provider(self):
        self.post(agent_key='original')
        self.assertEqual(self.post(base_url=self.urls[1]).status_code, 400)
        response = self.post('/agent-check', base_url=self.urls[1])
        self.assertIn('重新填写', response.text)
        self.http.assert_not_called()
        self.assertEqual(self.post(base_url=self.urls[1], agent_key='new').status_code, 303)
        self.assertEqual(tool_settings.load().agent_key, 'new')

    def test_blank_preserves_and_clear_restores_environment(self):
        os.environ['FOFA_API_KEY'] = 'env-key'
        self.post(fofa_key='from-settings')
        self.post(agent_key='saved', fofa_key='')
        self.assertEqual(tool_settings.load().effective_fofa_key, 'from-settings')
        self.post(clear_fofa_key='1', agent_key='', model='another-model')
        self.assertEqual(tool_settings.load().effective_fofa_key, 'env-key')
        self.assertEqual(tool_settings.load().agent_key, 'saved')
        page = self.client.get('/settings', auth=self.auth).text
        self.assertIn('已配置', page)
        main = page.split('<main', 1)[1].split('</main>', 1)[0]
        for text in ('用途', '环境变量', 'FOFA_API_KEY', 'Hunting', '/bug-race',
                     '所有登录用户共用', 'Key 在本机加密保存'):
            self.assertNotIn(text, main)
        self.assertIn('id="fofa_key"', main)
        self.assertIn('保存设置', main)
        self.assertNotIn('env-key', page)
        self.post(clear_agent_key='1')
        self.assertEqual(tool_settings.load().agent_key, '')

    def test_fofa_can_be_saved_when_agent_providers_are_disabled(self):
        self.urls.clear()
        self.assertEqual(self.post(fofa_key='only-fofa').status_code, 303)
        self.assertEqual(tool_settings.load().fofa_key, 'only-fofa')
        self.assertEqual(self.post(agent_key='unavailable').status_code, 400)

    def test_look_reads_saved_key_and_falls_back_without_restart(self):
        with self.assertRaises(fofa_inventory.ConfigurationError):
            fofa_inventory.run('example.invalid', 1)
        self.http.assert_not_called()
        os.environ['FOFA_API_KEY'] = 'env-key'
        self.http.return_value.content = b'{"results":[]}'
        self.http.return_value.json.return_value = {'results': []}
        for data, expected in (({'fofa_key': 'from-settings'}, 'from-settings'),
                               ({'clear_fofa_key': '1'}, 'env-key')):
            self.post(**data)
            response = self.post('/bug-race/look', fofa_note='example.invalid', asset_count='1')
            self.assertEqual(response.status_code, 303)
            self.assertEqual(self.http.call_args.kwargs['params']['key'], expected)
            self.assertNotIn(expected, self.client.get(response.location, auth=self.auth).text)

    def test_fofa_request_exception_does_not_log_credentials(self):
        self.post(fofa_key='sensitive-key')
        self.http.side_effect = requests.ConnectionError('URL with key=sensitive-key')
        with self.assertLogs(app.logger, 'WARNING') as logs, self.assertRaises(fofa_inventory.ApiError) as error:
            fofa_inventory.run('example.invalid', 1)
        self.assertNotIn('sensitive-key', str(error.exception))
        self.assertNotIn('sensitive-key', str(logs.output))

    def test_fofa_does_not_export_reflected_credentials(self):
        self.post(fofa_key='sensitive-key')
        self.http.return_value.content = b'{"key":"sensitive-key","results":[]}'
        self.http.return_value.json.return_value = {'key': 'sensitive-key', 'results': []}
        with self.assertRaises(fofa_inventory.ApiError) as error:
            fofa_inventory.run('example.invalid', 1)
        self.assertNotIn('sensitive-key', str(error.exception))
        self.assertFalse((Path(app.instance_path) / 'hunting-look').exists())

    def test_unreadable_settings_are_not_overwritten(self):
        self.post(fofa_key='previous')
        path = self.root / 'settings.enc'
        path.write_bytes(b'damaged')
        self.assertEqual(self.client.get('/settings', auth=self.auth).status_code, 500)
        self.assertEqual(self.post(fofa_key='replacement').status_code, 500)
        self.assertEqual(path.read_bytes(), b'damaged')


if __name__ == '__main__':
    unittest.main()
