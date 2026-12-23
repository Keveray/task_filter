import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from contextlib import closing
import app


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_db = app.DB
        app.DB = str(Path(cls.tmp.name) / 'test.sqlite3')
        app.init_db()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join()
        app.DB = cls.old_db; cls.tmp.cleanup()

    def setUp(self):
        with closing(app.connect()) as db, db:
            db.execute('DELETE FROM tasks')

    def request(self, path, method='GET', data=None):
        req = Request(self.base + path, method=method, data=None if data is None else json.dumps(data).encode(), headers={'Content-Type': 'application/json'})
        try:
            res = urlopen(req, timeout=5)
        except HTTPError as exc:
            res = exc
        with res:
            return res.status, json.load(res)

    def add(self, title, completed=False):
        code, data = self.request('/api/tasks', 'POST', {'title': title, 'completed': completed})
        self.assertEqual(code, 201)
        return data

    def tasks(self, **params):
        return self.request('/api/tasks?' + urlencode(params))

    def items(self, **params):
        code, data = self.tasks(**params)
        self.assertEqual(code, 200)
        return data['items']

    def test_search_filter_and_reset(self):
        a = self.add('Подготовить отчёт')
        b = self.add('Проверить ОТЧЁТ', True)
        c = self.add('Купить хлеб')
        self.assertEqual([x['id'] for x in self.items(q='  ОТЧЁТ ', status='active')], [a['id']])
        self.assertEqual([x['id'] for x in self.items(q='отчёт')], [b['id'], a['id']])
        self.assertEqual([x['id'] for x in self.items(q='  ', status='all')], [c['id'], b['id'], a['id']])
        self.assertEqual(self.items(q="%' OR 1=1 --"), [])
        self.assertEqual(self.tasks(status='bad')[0], 400)
        self.assertEqual(self.tasks(status='')[0], 400)

    def test_sort_ties(self):
        a = self.add('A'); b = self.add('B'); c = self.add('C')
        with closing(app.connect()) as db, db:
            db.execute('UPDATE tasks SET created_at = ?', ('2026-01-01',))
            db.execute('UPDATE tasks SET created_at = ? WHERE id = ?', ('2026-02-01', a['id']))
        self.assertEqual([x['id'] for x in self.items()], [a['id'], c['id'], b['id']])


    def test_pagination(self):
        for i in range(23): self.add(f'Задача {i}', i % 2 == 0)
        for page, size in [(1, 10), (2, 10), (3, 3), (4, 0)]:
            code, result = self.tasks(page=page)
            self.assertEqual(code, 200)
            self.assertEqual((len(result['items']), result['page'], result['limit'], result['total'], result['total_pages']), (size, page, 10, 23, 3))
        code, result = self.tasks(q='ЗАДАЧА', status='active', page=2, limit=5)
        self.assertEqual((code, len(result['items']), result['total'], result['total_pages']), (200, 5, 11, 3))
        self.assertTrue(all(not t['completed'] for t in result['items']))
        self.assertEqual([x['title'] for x in result['items']], ['Задача 11', 'Задача 9', 'Задача 7', 'Задача 5', 'Задача 3'])
        for params in [dict(page=0), dict(page=-1), dict(page='1.5'), dict(page=''), dict(limit=0), dict(limit=51), dict(limit='x')]:
            self.assertEqual(self.tasks(**params)[0], 400)
        self.assertEqual(self.tasks(page=10**30)[1]['items'], [])

    def test_empty_and_delete_last_page(self):
        self.assertEqual(self.tasks()[1], {'items': [], 'page': 1, 'limit': 10, 'total': 0, 'total_pages': 0})
        a = self.add('A'); self.add('B')
        self.assertEqual(self.tasks(page=2, limit=1)[1]['items'][0]['id'], a['id'])
        self.assertEqual(self.request(f"/api/tasks/{a['id']}", 'DELETE')[0], 200)
        self.assertEqual(self.tasks(page=2, limit=1)[1], {'items': [], 'page': 2, 'limit': 1, 'total': 1, 'total_pages': 1})


    def test_stats(self):
        path = '/api/tasks/stats'
        self.assertEqual(self.request(path), (200, {'total': 0, 'completed': 0, 'active': 0, 'completion_percent': 0}))
        a = self.add('Отчёт'); self.add('B', True); self.add('C', True); self.add('D'); self.add('E')
        self.assertEqual(self.request(path + '?q=missing&status=active&page=99')[1], {'total': 5, 'completed': 2, 'active': 3, 'completion_percent': 40})
        self.assertEqual(self.request(f"/api/tasks/{a['id']}", 'PATCH', {'completed': True})[0], 200)
        self.assertEqual(self.request(path)[1], {'total': 5, 'completed': 3, 'active': 2, 'completion_percent': 60})
        self.request(f"/api/tasks/{a['id']}", 'DELETE')
        self.assertEqual(self.request(path)[1], {'total': 4, 'completed': 2, 'active': 2, 'completion_percent': 50})

    def test_stats_rounding(self):
        for i in range(8): self.add(str(i), i == 0)
        self.assertEqual(self.request('/api/tasks/stats')[1]['completion_percent'], 13)


if __name__ == '__main__': unittest.main()
