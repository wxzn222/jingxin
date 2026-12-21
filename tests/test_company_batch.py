import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))

FAKE_WORKER = '''
import json, os, sys, time
from pathlib import Path
p = Path(sys.argv[-1])
j = json.loads(p.read_text(encoding='utf-8'))
start = time.monotonic()
time.sleep(j.get('delay', .15))
if j.get('fail'): sys.exit(9)
co = 'wrong-company' if j.get('wrong') else j['company']
value = {'task_id': j['task_id'], 'handoff': {'company_name': co,
         'pid': os.getpid(), 'start': start, 'end': time.monotonic(),
         'docs': j['docs']}, 'conclusion': {'company': co}}
(p.parent / 'result.json').write_text(json.dumps(value), encoding='utf-8')
print(j['company'])
'''


class CompanyBatchTests(unittest.TestCase):
    def batch(self):
        from precheck import company_batch
        return company_batch

    def test_default_and_external_concurrency_and_invalid_values(self):
        batch = self.batch()
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            self.assertEqual(batch.load_settings(work)['company_concurrency'], 8)
            path = work / '运行设置.json'
            path.write_text('{"company_concurrency": 3}', encoding='utf-8')
            self.assertEqual(batch.load_settings(work)['company_concurrency'], 3)
            for value in (0, 9, True, '8', 1.5):
                path.write_text(json.dumps({'company_concurrency': value}), encoding='utf-8')
                with self.assertRaises(ValueError):
                    batch.load_settings(work)

    def run_fake(self, jobs, workers=8):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        worker = root / 'fake.py'
        worker.write_text(FAKE_WORKER, encoding='utf-8')
        return self.batch().iter_reviews(jobs, root / 'tasks', workers,
                                        command=[sys.executable, str(worker)])

    def test_eight_overlap_with_unique_processes_and_materials(self):
        jobs = [{'company': f'company-{i}', 'docs': [f'only-{i}'], 'delay': .5}
                for i in range(17)]
        results = list(self.run_fake(jobs))
        self.assertEqual(len(results), 17)
        results.sort(key=lambda r: r[0])
        self.assertEqual(len({h['pid'] for _, h, _ in results}), 17)
        events = []
        for index, h, c in results:
            self.assertEqual(h['company_name'], jobs[index]['company'])
            self.assertEqual(h['docs'], jobs[index]['docs'])
            self.assertEqual(c['company'], jobs[index]['company'])
            events.extend([(h['start'], 1), (h['end'], -1)])
        active = peak = 0
        for _, delta in sorted(events):
            active += delta
            peak = max(peak, active)
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 8)

    def test_failure_does_not_skip_other_companies(self):
        batch = self.batch()
        jobs = [{'company': f'company-{i}', 'docs': [], 'fail': i == 0}
                for i in range(4)]
        finished = []
        with self.assertRaises(batch.BatchReviewError):
            for result in self.run_fake(jobs, 2):
                finished.append(result[0])
        self.assertEqual(sorted(finished), [1, 2, 3])

    def test_wrong_company_is_never_accepted(self):
        with self.assertRaises(self.batch().BatchReviewError):
            list(self.run_fake([{'company': 'right-company', 'docs': [], 'wrong': True}]))

    def test_atomic_cache_never_exposes_partial_json(self):
        from precheck.atomic_cache import read_text, write_text
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'same.json'
            write_text(path, json.dumps({'data': 'first'}))
            errors = []
            def writer(i):
                try:
                    for _ in range(20):
                        write_text(path, json.dumps({'data': str(i) * 10000}))
                except Exception as exc:
                    errors.append(('writer', exc))
            threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
            for thread in threads:
                thread.start()
            while any(thread.is_alive() for thread in threads):
                try:
                    self.assertIn('data', json.loads(read_text(path)))
                except Exception as exc:
                    errors.append(('reader', exc))
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
