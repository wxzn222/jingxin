import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from precheck import company_batch
from test_company_batch import FAKE_WORKER


class PartialBatchTests(unittest.TestCase):
    def test_failure_is_collected_and_success_is_retained(self):
        with tempfile.TemporaryDirectory() as td:
            worker = Path(td) / 'worker.py'
            worker.write_text(FAKE_WORKER, encoding='utf-8')
            failures = []
            jobs = [{'company': 'bad', 'docs': [], 'fail': True},
                    {'company': 'good', 'docs': []}]
            results = list(company_batch.iter_reviews(jobs, Path(td), 2,
                           command=[sys.executable, str(worker)], failures=failures))
            self.assertEqual([x[1]['company_name'] for x in results], ['good'])
            self.assertEqual(failures[0]['company'], 'bad')
            self.assertIn('error', failures[0])

    def test_timeout_does_not_accept_late_result(self):
        with tempfile.TemporaryDirectory() as td:
            worker = Path(td) / 'worker.py'
            worker.write_text(FAKE_WORKER, encoding='utf-8')
            failures = []
            with patch.object(company_batch, 'TASK_TIMEOUT', 3):
                result = list(company_batch.iter_reviews([
                    {'company': 'slow', 'docs': [], 'delay': 8},
                    {'company': 'good', 'docs': [], 'delay': .01}], Path(td), 2,
                    command=[sys.executable, str(worker)], failures=failures))
            self.assertEqual([x[1]['company_name'] for x in result], ['good'])
            self.assertIn('超时', failures[0]['error'])

    def test_state_preserves_inputs_and_only_retries_failed_company(self):
        from precheck import batch_state
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs = [{'company': c, 'docs': [{'path': c + '.pdf'}]} for c in ('甲', '乙')]
            state = batch_state.create(root, jobs, {'companies': {'乙': {}, '甲': {}}})
            batch_state.finish(state, '甲', error='超时')
            batch_state.finish(state, '乙')
            batch_state.save(root, state)
            loaded = batch_state.load(root)
            self.assertEqual(batch_state.status(loaded), '部分完成')
            self.assertEqual([j['company'] for j in batch_state.retry_jobs(loaded)], ['甲'])
            batch_state.finish(loaded, '甲')
            self.assertEqual(batch_state.status(loaded), '审查完成')
            self.assertEqual([(j['company'], j['docs']) for j in loaded['jobs']],
                             [(j['company'], j['docs']) for j in jobs])

    def test_retry_reloads_repaired_original_zip_and_refreshes_fingerprint(self):
        import zipfile
        import ingest
        import run_review
        from precheck import batch_state, paths
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inbox, unpacked, cache = root / 'inbox', root / 'unpacked', root / 'cache'
            inbox.mkdir(); unpacked.mkdir(); cache.mkdir()
            archive = inbox / '甲有限公司-其他附件.zip'
            archive.write_bytes(b'broken ZIP')
            with patch.object(paths, 'INBOX_DIR', inbox), patch.object(paths, 'UNPACKED_DIR', unpacked), \
                 patch.object(paths, 'CACHE_DIR', cache):
                docs = ingest.collect(['甲有限公司'], [], entries=[archive])
                state = batch_state.create(root / 'batch', [
                    {'company': '甲有限公司', 'docs': docs}], {'companies': {'甲有限公司': {}}})
                with zipfile.ZipFile(archive, 'w') as fixed:
                    fixed.writestr('甲有限公司/审计报告.pdf', b'%PDF-1.4 repaired')
                job = run_review.refresh_retry_job(state['jobs'][0], ['甲有限公司'])
            self.assertEqual(len(job['docs']), 1)
            self.assertNotIn('ingest_error', job['docs'][0])
            self.assertEqual(Path(job['docs'][0]['path']).name, '审计报告.pdf')
            self.assertEqual(job['docs'][0]['source_archive_path'], str(archive))
            self.assertEqual(job['source_fingerprints'][str(archive)], batch_state.fingerprint(archive))

    def test_all_failed_has_no_pass_result(self):
        from precheck import batch_state
        state = {'jobs': [{'company': '甲', 'docs': []}],
                 'companies': {'甲': {'status': 'failed', 'error': '无法读取'}}}
        self.assertEqual(batch_state.status(state), '审查未完成')
        h = batch_state.failure_handoff(state, '甲')
        self.assertEqual(h['review_result'], 'INCOMPLETE')
        self.assertEqual(h['materials'], [])

    def test_retry_keeps_outer_company_context_for_generic_archive_name(self):
        import zipfile
        import ingest
        import run_review
        from precheck import paths
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inbox, unpacked, cache = root / 'inbox', root / 'unpacked', root / 'cache'
            company_dir = inbox / '甲有限公司'
            company_dir.mkdir(parents=True)
            archive = company_dir / '附件.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('审计报告.pdf', b'%PDF-1.4')
            with patch.object(paths, 'INBOX_DIR', inbox), patch.object(paths, 'UNPACKED_DIR', unpacked), \
                 patch.object(paths, 'CACHE_DIR', cache):
                docs = ingest.collect(['甲有限公司'], [])
                job = run_review.refresh_retry_job({'company': '甲有限公司', 'docs': docs}, ['甲有限公司'])
            self.assertEqual(len(job['docs']), 1)
            self.assertNotIn('ingest_error', job['docs'][0])
            self.assertEqual(job['docs'][0]['company'], '甲有限公司')

    def test_retry_keeps_archive_context_after_source_was_temporarily_missing(self):
        import zipfile
        import run_review
        from precheck import paths
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / '附件.zip'
            job = {'company': '甲有限公司', 'docs': [
                {'company': '甲有限公司', 'path': str(root / '旧报告.pdf'),
                 'source_archive_path': str(archive), 'source_archive_company': '原名有限公司',
                 'source_company': '原名有限公司'}]}
            with patch.object(paths, 'UNPACKED_DIR', root / 'unpacked'), \
                 patch.object(paths, 'CACHE_DIR', root / 'cache'):
                run_review.refresh_retry_job(job, ['甲有限公司'])
                self.assertTrue(job['docs'][0].get('ingest_error'))
                with zipfile.ZipFile(archive, 'w') as z:
                    z.writestr('审计报告.pdf', b'%PDF-1.4')
                run_review.refresh_retry_job(job, ['甲有限公司'])
            self.assertEqual(len(job['docs']), 1)
            self.assertNotIn('ingest_error', job['docs'][0])
            self.assertEqual(job['docs'][0]['company'], '甲有限公司')

    def test_retry_does_not_drop_unmatched_archive_when_other_files_exist(self):
        import zipfile
        import run_review
        from precheck import paths
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / '材料.zip'
            loose = root / '其他.pdf'
            loose.write_bytes(b'%PDF-1.4')
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('乙有限公司/报告.pdf', b'%PDF-1.4')
            job = {'company': '甲有限公司', 'docs': [
                {'company': '甲有限公司', 'path': str(loose)},
                {'company': '甲有限公司', 'path': str(root / '旧.pdf'),
                 'source_archive_path': str(archive)}]}
            with patch.object(paths, 'UNPACKED_DIR', root / 'unpacked'), \
                 patch.object(paths, 'CACHE_DIR', root / 'cache'):
                run_review.refresh_retry_job(job, ['甲有限公司', '乙有限公司'])
            self.assertEqual(len(job['docs']), 2)
            self.assertTrue(any(d.get('ingest_error') for d in job['docs']))
            self.assertFalse(any(d.get('company') == '乙有限公司' for d in job['docs']))

    def test_retry_updates_same_batch_and_keeps_success_bytes(self):
        from precheck import batch_state, paths
        import run_review
        import report
        with tempfile.TemporaryDirectory() as td:
            run = paths.RunLayout(Path(td) / '本批').mkdirs()
            jobs = [{'company': c, 'docs': [], 'declared': []} for c in ('乙有限公司', '甲有限公司')]
            state = batch_state.create(run.root, jobs, {'companies': {'甲有限公司': {}, '乙有限公司': {}}})
            def first(jobs, directory, workers, **kwargs):
                kwargs['failures'].append({'company': '甲有限公司', 'error': '超时', 'type': 'TimeoutExpired'})
                yield 0, {'company_name': '乙有限公司', 'review_result': 'PASS_FORMAL',
                          'materials': [], 'application': {}, 'provenance': {'file_index': {}}}, {}
            with patch.object(company_batch, 'iter_reviews', side_effect=first), patch.object(run_review, 'card_md', return_value='结论'):
                run_review.execute_batch(run, state, jobs, 2)
            success = (run.handoff / '乙有限公司.json').read_bytes()
            self.assertEqual(batch_state.status(state), '部分完成')
            rows = run_review.publish_summary(run, state)
            self.assertEqual([r['企业名称'] for r in rows], ['甲有限公司', '乙有限公司'])
            self.assertEqual(rows[0]['结论'], '审查未完成')
            def retry(jobs, directory, workers, **kwargs):
                self.assertEqual([j['company'] for j in jobs], ['甲有限公司'])
                yield 0, {'company_name': '甲有限公司', 'review_result': 'PASS_FORMAL',
                          'materials': [], 'application': {}, 'provenance': {'file_index': {}}}, {}
            with patch.object(company_batch, 'iter_reviews', side_effect=retry), patch.object(run_review, 'card_md', return_value='补审结论'):
                run_review.execute_batch(run, state, batch_state.retry_jobs(state), 2)
            self.assertEqual((run.handoff / '乙有限公司.json').read_bytes(), success)
            self.assertEqual(batch_state.status(batch_state.load(run.root)), '审查完成')
            self.assertEqual(len(state['companies']['甲有限公司']['attempts']), 2)
            self.assertEqual(len(json.loads((run.handoff / '_all.json').read_text(encoding='utf-8'))), 2)


if __name__ == '__main__':
    unittest.main()
