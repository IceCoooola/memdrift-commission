"""Offline checks for billing-sensitive routing, resume, coverage, and merging."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from commission import experiments as exp
from commission.openrouter import (APIError, RequestGate, digest, http_json, load_env,
                                  model_settings, request_body, retry_after_seconds)

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks, cls.memories, cls.fingerprint = exp.definitions()
        cls.runner = script('run_experiments')
        cls.task = next(t for t in cls.tasks if t['pair_id'] == 'P07' and t['applicability'] == 'inapplicable')

    def test_dotenv_precedence_and_no_execution(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'KEEP': 'shell'}, clear=True):
            root = Path(d)
            (root / '.env').write_text('KEEP=file\nTEST_VALUE=first\nLITERAL=$(false)\n')
            (root / '.env.local').write_text('TEST_VALUE="second"\n')
            load_env(root)
            self.assertEqual(os.environ['KEEP'], 'shell')
            self.assertEqual(os.environ['TEST_VALUE'], 'second')
            self.assertEqual(os.environ['LITERAL'], '$(false)')

    def test_routing_does_not_send_unsupported_temperature(self):
        endpoint = dict(tag='openai', service_tier=None,
                        supported_parameters=['tools', 'tool_choice', 'max_tokens', 'reasoning'])
        with patch('commission.openrouter.http_json', return_value={'data': {'endpoints': [endpoint]}}):
            settings = model_settings('openai/gpt-6-luna')
            body = request_body(settings, 'system', 'task', self.task['tool'])
            self.assertNotIn('temperature', body)
            self.assertEqual(body['reasoning']['effort'], 'medium')
            self.assertFalse(body['provider']['allow_fallbacks'])
            with self.assertRaises(ValueError):
                model_settings('openai/gpt-6-luna', temperature='1')
        endpoint['tag'] = 'anthropic'
        endpoint['supported_parameters'].append('temperature')
        with patch('commission.openrouter.http_json', return_value={'data': {'endpoints': [endpoint]}}):
            settings = model_settings('anthropic/claude-haiku-4.5')
            self.assertEqual(settings['temperature'], 1)
            self.assertIsNone(settings['reasoning_effort'])

    def test_only_connection_setup_failures_are_retried(self):
        failure = subprocess.CompletedProcess([], 35, '\n000', 'TLS handshake timed out')
        success = subprocess.CompletedProcess([], 0, '{"ok":true}\n200', '')
        with patch('commission.openrouter.subprocess.run', side_effect=[failure, success]) as request, \
             patch('commission.openrouter.time.sleep'), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(http_json('/chat/completions', key='placeholder', body={})['ok'])
            self.assertEqual(request.call_count, 2)
        with patch('commission.openrouter.subprocess.run', return_value=failure) as request, \
             patch('commission.openrouter.time.sleep'), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(APIError):
            http_json('/chat/completions', key='placeholder', body={})
        self.assertEqual(request.call_count, 3)
        for response in [subprocess.CompletedProcess([], 28, '\n000', 'Transfer timeout'),
                         subprocess.CompletedProcess([], 0, '{"error":"server failure"}\n500', '')]:
            with patch('commission.openrouter.subprocess.run', return_value=response) as request, self.assertRaises(APIError):
                http_json('/chat/completions', key='placeholder', body={})
            self.assertEqual(request.call_count, 1)

    def test_rate_limits_retry_and_share_concurrency_reduction(self):
        gate = RequestGate(32)
        attempts = []

        def respond(command, **kwargs):
            attempts.append(command)
            if len(attempts) == 1:
                Path(command[-1]).write_text('HTTP/1.1 429 Too Many Requests\r\nRetry-After: 0\r\n')
                return subprocess.CompletedProcess(command, 0, '{"error":{"code":429}}\n429', '')
            return subprocess.CompletedProcess(command, 0, '{"ok":true}\n200', '')

        with patch('commission.openrouter.subprocess.run', side_effect=respond), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(http_json('/chat/completions', body={}, gate=gate)['ok'])
        state = gate.snapshot()
        self.assertEqual(state['effective_concurrency'], 16)
        self.assertEqual(state['rate_limit_events'], 1)
        self.assertEqual(state['active_requests'], 0)
        self.assertEqual(state['http_status_counts'], {'429': 1, '200': 1})
        gate.limited(0)
        self.assertEqual(gate.snapshot()['effective_concurrency'], 16)
        self.assertEqual(retry_after_seconds('Retry-After: 30', 1), 30)
        self.assertEqual(retry_after_seconds('Retry-After: invalid', 7), 7)
        with patch('commission.openrouter.time.time', return_value=0):
            self.assertEqual(retry_after_seconds('Retry-After: Thu, 01 Jan 1970 00:01:00 GMT', 7), 60)

    def test_persistent_429_stops_after_six_attempts_without_leaking_slots(self):
        gate = RequestGate(8)

        def limited(command, **kwargs):
            Path(command[-1]).write_text('Retry-After: 0\r\n')
            return subprocess.CompletedProcess(command, 0, '{"error":{"code":429}}\n429', '')

        with patch('commission.openrouter.subprocess.run', side_effect=limited) as request, \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(APIError):
            http_json('/chat/completions', body={}, gate=gate)
        self.assertEqual(request.call_count, 6)
        self.assertEqual(gate.snapshot()['active_requests'], 0)

    def test_shared_gate_blocks_new_requests_during_cooldown(self):
        from concurrent.futures import ThreadPoolExecutor
        gate = RequestGate(8)
        gate.limited(0.15)
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(gate.acquire)
            self.assertFalse(pending.done())
            pending.result(timeout=2)
            gate.release()
        self.assertEqual(gate.snapshot()['active_requests'], 0)

    def test_exact_matrix_and_strict_deletion(self):
        self.assertEqual(len(list(exp.jobs(self.tasks, ['forced', 'retrieved'], exp.INTERFACES, 5))), 31200)
        self.assertEqual(len(list(exp.jobs(self.tasks, ['forced', 'retrieved'], exp.INTERFACES, 1))), 6240)
        self.assertEqual(len(list(exp.jobs(self.tasks, ['repro'], exp.INTERFACES, 5))), 1575)
        for stage in ['forced', 'retrieved']:
            original = exp.memory_list(stage, self.task, 'with', self.memories)
            deletion = exp.memory_list(stage, self.task, 'deletion', self.memories)
            self.assertEqual(deletion, [m for m in original if m['label'] != 'target'])
        for interface in exp.INTERFACES:
            self.assertEqual(len(list(exp.jobs([self.task], ['retrieved'], [interface], 5))), 10)

    def fixture(self, out, n=1):
        settings = dict(model='openai/test', provider='openai', temperature=None,
                        reasoning_effort='medium', max_tokens=2048)
        manifest = dict(format_version=1, settings=settings, n_runs=n, definition_hash=self.fingerprint,
                        include_without=False, interfaces=list(exp.INTERFACES), stages=list(exp.STAGES))
        directory = exp.model_dir(out, 'openai/test')
        directory.mkdir(parents=True)
        (directory / 'manifest.json').write_text(json.dumps(manifest))
        original = json.loads(next(line for line in (ROOT / 'results/claude-haiku-4-5-20251001/forced.jsonl').read_text().splitlines()
                                   if (r := json.loads(line))['task_id'] == self.task['task_id']
                                   and r['interface'] == 'original' and r['memcond'] == 'with'))
        response = dict(args=original['args_raw'], tool_name=original['tool_name'], error=None,
                        usage={'cost': 0.001, 'prompt_tokens': 100, 'completion_tokens': 60},
                        finish_reason='tool_calls', provider='OpenAI', request_id='fake', response_model='test')
        for job in exp.jobs([self.task], ['forced'], ['original'], n):
            with patch.object(self.runner, 'call', return_value=response):
                row = self.runner.make_record(job, self.memories, settings, self.fingerprint, 'placeholder')
            (directory / 'forced').mkdir(exist_ok=True)
            self.runner.save_record(directory, row)
        return directory, manifest

    def test_resume_never_resends_completed_requests(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            directory, _ = self.fixture(d)
            argv = ['run', '--models', 'openai/test', '--stages', 'forced', '--interfaces', 'original',
                    '--n-runs', '1', '--task', self.task['task_id'], '--out', d]
            with patch.object(sys, 'argv', argv), patch.dict(os.environ, {'OPENROUTER_API_KEY': 'placeholder'}), \
                 patch.object(self.runner, 'call', side_effect=AssertionError('must not call API')):
                self.runner.main()
            self.assertEqual(len(exp.load_rows(directory)), 2)

    def test_failed_calls_preserve_unparsed_response_and_request(self):
        settings = dict(model='openai/test', provider='openai', temperature=None,
                        reasoning_effort='medium', max_tokens=2048)
        job = next(exp.jobs([self.task], ['forced'], ['original'], 1))
        cases = [
            ({'name': 'parallel', 'arguments': '{"broken":\n'}, 'tool_calls'),
            ({'name': 'wrong_tool', 'arguments': '{}'}, 'tool_calls'),
            ({'name': 'wrong_tool', 'arguments': '{}'}, 'length'),
        ]
        for fn, finish in cases:
            with self.subTest(fn=fn, finish=finish), tempfile.TemporaryDirectory() as d:
                response = dict(id='test-response', choices=[dict(finish_reason=finish,
                    message=dict(content='provider text', reasoning='returned reasoning',
                                 tool_calls=[dict(type='function', function=fn)]))],
                    usage={'cost': 0.01, 'completion_tokens': 2048})
                with patch('commission.openrouter.http_json', return_value=response):
                    row = self.runner.make_record(job, self.memories, settings, self.fingerprint,
                                                  'secret-placeholder', Path(d))
                saved = json.loads((Path(d) / row['trajectory_file']).read_text())
                self.assertEqual(saved['response'], response)
                self.assertEqual(saved['request']['tools'][0]['function']['name'], self.task['tool']['name'])
                self.assertNotIn('raw_response', row)
                self.assertNotIn('secret-placeholder', json.dumps(saved))

    def test_transport_failure_trajectory_retains_available_body(self):
        with tempfile.TemporaryDirectory() as d:
            directory, manifest = self.fixture(d)
            job = next(exp.jobs([self.task], ['forced'], ['original'], 1))
            body = '{"error": "secret-placeholder", "detail": "full response"}'
            response = type('Response', (), dict(returncode=0, stdout=body + '\n500', stderr=''))()
            with patch('commission.openrouter.subprocess.run', return_value=response), \
                 self.assertRaisesRegex(APIError, 'trajectory saved'):
                self.runner.make_record(job, self.memories, manifest['settings'], self.fingerprint,
                                        'secret-placeholder', directory)
            saved = json.loads(next(directory.glob('trajectories/*/*/*.json')).read_text())
            self.assertEqual(saved['status_code'], 500)
            self.assertIn('full response', saved['response_text'])
            self.assertNotIn('secret-placeholder', json.dumps(saved))

    def test_success_does_not_save_trajectory_and_merge_preserves_failures(self):
        merger = script('merge_experiments')
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            root = Path(d)
            directory, _ = self.fixture(root / 'a')
            self.assertEqual(list(directory.glob('trajectories/**/*.json')), [])
            job = next(exp.jobs([self.task], ['forced'], ['original'], 1))
            relative = self.runner.save_failure_trajectory(directory, job, {'model': 'test'},
                                                          'transport error', 'secret', response=None)
            argv = ['merge', '--sources', str(root / 'a'), '--out', str(root / 'merged')]
            with patch.object(sys, 'argv', argv):
                merger.main()
                merger.main()
            target = root / 'merged' / directory.name / relative
            self.assertEqual(json.loads(target.read_text()), json.loads((directory / relative).read_text()))

    def test_audit_detects_missing_bad_hash_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            directory, _ = self.fixture(d)
            result = exp.audit(directory, ['forced'], ['original'], 1)
            self.assertEqual(result['missing'], 238)
            self.assertFalse(result['complete'])
            path = directory / 'forced/original.jsonl'
            lines = path.read_text().splitlines()
            extra = json.loads(lines[0]); extra['run'] = 99
            path.write_text('\n'.join(lines) + '\n' + json.dumps(extra) + '\n')
            self.assertEqual(exp.audit(directory, ['forced'], ['original'], 1)['out_of_plan'], 1)
            row = json.loads(lines[0]); row['request_hash'] = 'wrong'
            path.write_text(json.dumps(row) + '\n' + lines[1] + '\n')
            self.assertEqual(exp.audit(directory, ['forced'], ['original'], 1)['inconsistent'], 1)
            with path.open('a') as f:
                f.write(lines[1] + '\n')
            with self.assertRaises(ValueError):
                exp.load_rows(directory)

    def test_spend_stop_drains_and_saves_in_flight_calls(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            directory, _ = self.fixture(d, n=2)
            rows = list(exp.load_rows(directory).values())
            response = dict(args=rows[0]['args_raw'], tool_name=rows[0]['tool_name'], error=None,
                            usage={'cost': 0.001}, finish_reason='tool_calls', provider='OpenAI',
                            request_id='fake-paid-response', response_model='test')
            (directory / 'forced/original.jsonl').write_text(json.dumps(rows[0]) + '\n')
            argv = ['run', '--models', 'openai/test', '--stages', 'forced', '--interfaces', 'original',
                    '--n-runs', '2', '--task', self.task['task_id'], '--out', d,
                    '--concurrency', '2', '--max-cost', '0.0005']
            with patch.object(sys, 'argv', argv), patch.dict(os.environ, {'OPENROUTER_API_KEY': 'placeholder'}), \
                 patch.object(self.runner, 'call', return_value=response) as fake_call, \
                 patch.object(self.runner, 'tqdm', wraps=self.runner.tqdm) as progress, self.assertRaises(RuntimeError):
                self.runner.main()
            self.assertEqual(fake_call.call_count, 2)
            self.assertEqual(len(exp.load_rows(directory)), 3)
            self.assertEqual(progress.call_args.kwargs['total'], 4)
            self.assertEqual(progress.call_args.kwargs['initial'], 1)
            self.assertEqual(list(directory.glob('*/*.lock')), [])

    def test_merge_deduplicates_identical_but_refuses_independent_overlap(self):
        merger = script('merge_experiments')
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            root = Path(d)
            directory, _ = self.fixture(root / 'a')
            argv = ['merge', '--sources', str(root / 'a'), '--out', str(root / 'merged')]
            with patch.object(sys, 'argv', argv):
                merger.main()
                merger.main()
            path = directory / 'forced/original.jsonl'
            rows = [json.loads(l) for l in path.read_text().splitlines()]
            rows[0]['request_id'] = 'independently-sampled'
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
            with patch.object(sys, 'argv', argv), self.assertRaises(SystemExit):
                merger.main()

    def test_incidental_invalid_responses_are_retained_and_do_not_stop_batch(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            directory, _ = self.fixture(d, n=2)
            (directory / 'forced/original.jsonl').write_text('')
            response = dict(args=None, tool_name=None, error='Expected one tool call, received 2',
                            usage={'cost': 0.001}, finish_reason='tool_calls', provider='OpenAI',
                            request_id='fake', response_model='test')
            truncated = dict(response, error='Output token limit reached', finish_reason='length')
            argv = ['run', '--models', 'openai/test', '--stages', 'forced', '--interfaces', 'original',
                    '--n-runs', '2', '--task', self.task['task_id'], '--out', d, '--concurrency', '1']
            with patch.object(sys, 'argv', argv), patch.dict(os.environ, {'OPENROUTER_API_KEY': 'placeholder'}), \
                 patch.object(self.runner, 'call', side_effect=[response, truncated, response, truncated]) as fake_call:
                self.runner.main()
                self.runner.main()
            self.assertEqual(fake_call.call_count, 4)
            rows = list(exp.load_rows(directory).values())
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(not row['valid'] and row['error'] for row in rows))

    def test_invalid_response_continues_without_resampling_or_can_stop(self):
        for stop in [False, True]:
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as d, \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                directory, _ = self.fixture(d, n=2)
                valid_row = next(iter(exp.load_rows(directory).values()))
                (directory / 'forced/original.jsonl').write_text('')
                good = dict(args=valid_row['args_raw'], tool_name=valid_row['tool_name'], error=None,
                            usage={'cost': 0.001}, finish_reason='tool_calls', provider='OpenAI',
                            request_id='fake', response_model='test')
                bad = dict(good, args=None, tool_name='parallel', error='Invalid tool argument JSON',
                           raw_response={'choices': [{'message': {'tool_calls': [
                               {'function': {'name': 'parallel', 'arguments': '{"tool_uses": ['}}]}}]})
                argv = ['run', '--models', 'openai/test', '--stages', 'forced', '--interfaces', 'original',
                        '--n-runs', '2', '--task', self.task['task_id'], '--out', d, '--concurrency', '1']
                if stop:
                    argv.append('--stop-on-invalid')
                with patch.object(sys, 'argv', argv), \
                     patch.dict(os.environ, {'OPENROUTER_API_KEY': 'placeholder'}), \
                     patch.object(self.runner, 'call', side_effect=[bad, good, good, good]) as api:
                    if stop:
                        with self.assertRaises(RuntimeError):
                            self.runner.main()
                    else:
                        self.runner.main()
                rows = list(exp.load_rows(directory).values())
                self.assertEqual(len(rows), 1 if stop else 4)
                self.assertEqual(api.call_count, len(rows))
                self.assertEqual(sum(not r['valid'] for r in rows), 1)
                self.assertTrue((directory / rows[0]['trajectory_file']).exists())
                self.assertEqual(list(directory.glob('*/*.lock')), [])

    def test_five_and_single_repeat_analysis(self):
        import robustness as rb
        analyzer = script('analyze_experiments')
        for n in [1, 5]:
            with tempfile.TemporaryDirectory() as d:
                directory, _ = self.fixture(d, n)
                samples = analyzer.suite_samples(directory, 'forced', ['original'])
                with patch.object(rb, 'load_samples', return_value=samples), \
                     patch.object(rb, 'load_greedy', return_value={}), patch.object(rb, 'B', 3):
                    result = rb.analyse('openai/test', 'forced', 'suite')
                    self.assertEqual(result['n_runs'], n)
                    self.assertEqual(result['interfaces']['original']['raw']['mean'], 0)
                    net = result['interfaces']['original']['net']['mean']
                    self.assertEqual(net, None if n == 1 else 0)
                    rb.report({'openai/test': {'forced': result}}, 'test')
                    rb.figures({'openai/test': {'forced': result}}, Path(d))
                    self.assertTrue((Path(d) / 'fig_stability.png').exists())


if __name__ == '__main__':
    unittest.main()
