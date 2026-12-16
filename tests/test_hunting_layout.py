import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server import app, fofa_inventory, hunting_cases, hunting_repositories, reloader


class HuntingLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, 'instance_path', str(self.root)))
        self.enterContext(patch.object(reloader, 'get_config', return_value={'SERVER_PASSWORD': 'test'}))
        self.client = app.test_client()
        self.auth = ('user', 'test')
        self.repo_id = 'CVE-2026-142748'
        self.repo = self.root / 'hunting-repos' / self.repo_id
        self.repo.mkdir(parents=True)
        self.editor = '/bug-race/repos/' + self.repo_id + '/edit'

    def post(self, url, **data):
        return self.client.post(url, data=data, auth=self.auth, headers={'Origin': 'http://localhost'})

    def test_cve_dropdown_starts_blank_and_uses_local_ids(self):
        page = self.client.get('/bug-race?q=' + self.repo_id, auth=self.auth).text
        select = page.split('id="hunting-cve"', 1)[1].split('</select>', 1)[0]
        self.assertIn('name="q"', select)
        self.assertIn('<option value=""></option>', select)
        self.assertIn(f'<option value="{self.repo_id}">{self.repo_id}', select)
        self.assertNotIn(' selected', select)

    def test_no_automatic_report_selection(self):
        report = {'id': 'a' * 24, 'fofa_query': 'test', 'valid_count': 0}
        with patch.object(fofa_inventory, 'list_reports', return_value=[report]), \
                patch.object(fofa_inventory, 'latest_report', return_value=report), \
                patch.object(fofa_inventory, 'load_assets') as load:
            page = self.client.get('/bug-race', auth=self.auth).text
            self.assertIn('<option value=""></option>', page)
            self.assertNotIn(' selected>', page)
            old_link = self.client.get('/bug-race?look_id=' + report['id'], auth=self.auth)
            self.assertNotIn(' selected>', old_link.text)
            self.assertIn('<table class="repository-file-table repository-index">', page)
            for label in ('漏洞名称', '组件描述', '操作'):
                self.assertIn(f'<th scope="col">{label}</th>', page)
            self.assertIn('value="' + report['id'] + '"', page)
            self.assertEqual(self.post('/bug-race/hunt', q=self.repo_id).status_code, 400)
            load.assert_not_called()

    def test_repository_labels_and_conflicts(self):
        hunting_cases.save_notes(self.repo_id, {'review_notes': 'keep'}, '')
        data = {'name': 'Test <label>', 'target_framework': '组件说明'}
        self.assertEqual(self.post(self.editor, **data).status_code, 303)
        page = self.client.get('/bug-race', auth=self.auth).text
        self.assertIn('Test &lt;label&gt;', page)
        self.assertIn('组件说明', page)
        self.assertIn(f'<th scope="row">{self.repo_id}</th>', page)
        self.assertNotIn('Test &lt;label&gt;', page.split('<tbody>', 1)[1])
        self.assertEqual(self.post(self.editor, **data).status_code, 409)
        self.assertEqual(hunting_cases.get_case(self.repo_id, None)['notes']['review_notes'], 'keep')

    def test_document_edit(self):
        path = self.repo / 'README.md'
        path.write_bytes(b'old\r\n')
        url = self.editor + '/README.md'
        version = hunting_repositories.read_document(self.repo_id, path.name)['version']
        self.assertEqual(self.client.post(url, auth=self.auth).status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.post(url, version=version, content='new\n').status_code, 303)
        self.assertEqual(self.post(url, version=version, content='other').status_code, 409)
        self.assertEqual(path.read_bytes(), b'new\r\n')

    def test_readonly_paths(self):
        (self.repo / 'image.txt').write_bytes(b'\0')
        (self.repo / 'run.py').touch()
        (self.repo / 'link').symlink_to(self.root, target_is_directory=True)
        (self.root / 'outside.md').touch()
        (self.repo / '.git').mkdir()
        (self.repo / '.git' / 'hidden.md').touch()
        for name in ('image.txt', 'run.py', 'link/outside.md', '.git/hidden.md'):
            self.assertEqual(self.post(self.editor + '/' + name, content='changed').status_code, 404)
