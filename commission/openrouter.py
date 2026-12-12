"""OpenRouter transport and configuration for reproducible experiment runs.

Separate from the historical client so old cache replay remains unchanged.
"""
import hashlib
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = 'https://openrouter.ai/api/v1'


def load_env(root=ROOT):
    """Environment > .env.local > .env; parse data only, never execute shell."""
    values = {}
    for name in ('.env', '.env.local'):
        path = root / name
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:]
            key, sep, value = line.partition('=')
            if not sep:
                raise ValueError(f'{name}: expected NAME=value')
            value = value.strip()
            if value[:1] in ('"', "'"):
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError(f'{name}: unmatched quotes')
                value = value[1:-1]
            else:
                value = value.split(' #', 1)[0].rstrip()
            values[key.strip()] = value
    for key, value in values.items():
        os.environ.setdefault(key, value)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def atomic_json(path, value):
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')
        temp = Path(f.name)
    temp.replace(path)


def ensure_manifest(path, value):
    """Publish a complete manifest atomically, without replacing another shard's."""
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        json.dump(value, f, indent=2)
        f.write('\n')
        temp = Path(f.name)
    try:
        try:
            os.link(temp, path)
        except FileExistsError:
            if json.loads(path.read_text()) != value:
                raise ValueError('Another shard created an incompatible manifest')
    finally:
        temp.unlink(missing_ok=True)


class APIError(RuntimeError):
    def __init__(self, message, *, response_text=None, status_code=None, response=None):
        super().__init__(message)
        self.response_text = response_text
        self.status_code = status_code
        self.response = response


def retry_after_seconds(headers, default):
    """Accept delta-seconds or an HTTP date; last header wins after proxy hops."""
    value = None
    for line in headers.splitlines():
        name, sep, content = line.partition(':')
        if sep and name.lower().strip() == 'retry-after':
            value = content.strip()
    if value is not None:
        try:
            seconds = float(value)
            return max(0.0, seconds) if math.isfinite(seconds) else default
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError):
                pass
    return default


class RequestGate:
    """Shared per-model cooldown and adaptive concurrency across worker threads."""

    def __init__(self, concurrency=1, status_path=None):
        self.maximum = self.target = concurrency
        self.active = 0
        self.cooldown_until = 0.0
        self.condition = threading.Condition()
        self.rate_limit_events = self.connection_retries = self.successes = 0
        self.http_status_counts = {}
        self.last_reduction = float('-inf')
        self.status_path = status_path
        self.last_write = 0.0

    def acquire(self):
        with self.condition:
            while self.active >= self.target or time.monotonic() < self.cooldown_until:
                self.condition.wait(timeout=1)
            self.active += 1

    def release(self):
        with self.condition:
            self.active -= 1
            self.condition.notify_all()

    def note_status(self, status):
        with self.condition:
            name = str(status)
            self.http_status_counts[name] = self.http_status_counts.get(name, 0) + 1
            if 200 <= status < 300:
                self.successes += 1

    def note_setup_retry(self):
        with self.condition:
            self.connection_retries += 1

    def limited(self, seconds):
        with self.condition:
            now = time.monotonic()
            self.rate_limit_events += 1
            # Concurrent rejections in one burst share one reduction/cooldown.
            if now - self.last_reduction >= 5:
                self.target = max(1, self.target // 2)
                self.last_reduction = now
            self.cooldown_until = max(self.cooldown_until, now + seconds)
            self.condition.notify_all()
            target = self.target
        self.publish(force=True)
        return target

    def snapshot(self):
        with self.condition:
            return dict(configured_concurrency=self.maximum, effective_concurrency=self.target,
                        active_requests=self.active, cooldown_remaining_seconds=round(max(
                            0, self.cooldown_until - time.monotonic()), 1),
                        rate_limit_events=self.rate_limit_events, connection_retries=self.connection_retries,
                        http_status_counts=dict(self.http_status_counts), successful_http_responses=self.successes)

    def publish(self, force=False, **extra):
        if self.status_path is None:
            return
        with self.condition:
            now = time.monotonic()
            if not force and now - self.last_write < 1:
                return
            self.last_write = now
            atomic_json(self.status_path, dict(updated_unix=time.time(), **self.snapshot(), **extra))


def http_json(path, key=None, body=None, gate=None):
    """curl uses the system trust store; no credentials in argv or files.

    Retry connection-setup failures only (DNS, connect, TLS handshake), at most
    three attempts. HTTP 429 gets shared cooldown and up to six attempts.
    Never retry an ambiguous transfer timeout or other HTTP error.
    """
    if key and ('\n' in key or '\r' in key):
        raise APIError('API key contains a newline')
    cmd = ['curl', '--disable', '--silent', '--show-error', '--proto', '=https',
           '--max-time', '180', '--header', '@-', '--write-out', '\n%{http_code}']
    headers = 'Content-Type: application/json\n'
    if key:
        headers += f'Authorization: Bearer {key}\n'
    if body is not None:
        cmd += ['--data-binary', json.dumps(body)]
    cmd += [API + path]
    env = {k: v for k, v in os.environ.items() if not k.endswith('API_KEY')}
    gate = gate or RequestGate()
    setup_failures = rate_failures = 0
    while True:
        gate.acquire()
        try:
            with tempfile.NamedTemporaryFile(mode='w+') as response_headers:
                try:
                    r = subprocess.run(cmd + ['--dump-header', response_headers.name], input=headers,
                                       text=True, capture_output=True, env=env, timeout=190)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    partial = getattr(exc, 'stdout', None)
                    if isinstance(partial, bytes):
                        partial = partial.decode('utf-8', errors='replace')
                    if key and partial:
                        partial = partial.replace(key, '[REDACTED]')
                    raise APIError(f'{type(exc).__name__}; check OpenRouter activity before retrying',
                                   response_text=partial) from None
                header_text = Path(response_headers.name).read_text(errors='replace')
            code = int(r.stdout.rsplit('\n', 1)[-1]) if not r.returncode else 0
            if code:
                gate.note_status(code)
            if code == 429:
                rate_failures += 1
                delay = retry_after_seconds(header_text, min(60, 2 ** rate_failures) + random.random())
                target = gate.limited(delay)
                print(f'HTTP 429: shared cooldown {delay:.1f}s; effective concurrency={target}; '
                      f'attempt {rate_failures}/6', file=sys.stderr, flush=True)
                if rate_failures >= 6:
                    raise APIError('HTTP 429 persists after six attempts; results checkpointed, manual review needed')
        finally:
            gate.release()
        if code == 429:
            continue
        setup_failure = r.returncode in (6, 7, 35) and r.stdout.strip() in ('', '000')
        if not setup_failure:
            break
        setup_failures += 1
        if setup_failures >= 3:
            break
        gate.note_setup_retry()
        print(f'Connection setup failure (curl {r.returncode}); retry {setup_failures + 1}/3', file=sys.stderr, flush=True)
        time.sleep(2 ** (setup_failures - 1))
    clean = lambda s: s.replace(key, '[REDACTED]') if key else s
    if r.returncode:
        raise APIError(clean(r.stderr)[:800], response_text=clean(r.stdout))
    payload, code = r.stdout.rsplit('\n', 1)
    if not 200 <= int(code) < 300:
        raise APIError(f'HTTP {code}: {clean(payload)[:1200]}',
                       response_text=clean(payload), status_code=int(code))
    try:
        result = json.loads(payload)
    except ValueError:
        raise APIError('Invalid JSON response; check OpenRouter activity before retrying',
                       response_text=clean(payload), status_code=int(code)) from None
    if result.get('error'):
        raise APIError(clean(json.dumps(result['error']))[:1200],
                       response_text=clean(payload), status_code=int(code), response=result)
    return result


def model_settings(model, provider=None, temperature='auto', reasoning='auto', max_tokens=2048):
    """Resolve supported settings once, before any paid request."""
    if '/' not in model:
        raise ValueError('Use a full OpenRouter ID, e.g. openai/gpt-6-luna')
    provider = provider or {'anthropic': 'anthropic', 'openai': 'openai'}.get(model.split('/')[0])
    if not provider:
        raise ValueError('For other model publishers, specify --provider with an OpenRouter provider slug')
    info = http_json(f'/models/{model}/endpoints')['data']
    endpoints = [e for e in info['endpoints']
                 if e.get('tag', '').split('/')[0].lower() == provider.lower()
                 and not e.get('service_tier')]
    required = {'tools', 'tool_choice', 'max_tokens'}
    if temperature not in ('auto', 'omit'):
        required.add('temperature')
    if reasoning not in ('auto', 'omit'):
        required.add('reasoning')
    endpoints = [e for e in endpoints if required <= set(e.get('supported_parameters', []))
                 and e.get('supports_tool_choice', {}).get('required', True)]
    if not endpoints:
        raise ValueError(f'{model}: no standard {provider} endpoint supports {sorted(required)}')
    # Only send optional settings shared by eligible endpoints.
    supported = set.intersection(*(set(e['supported_parameters']) for e in endpoints))
    temp = (1.0 if 'temperature' in supported else None) if temperature == 'auto' else (
        None if temperature == 'omit' else float(temperature))
    effort = ('medium' if model.startswith('openai/') and 'reasoning' in supported else None) if reasoning == 'auto' else (
        None if reasoning == 'omit' else reasoning)
    return dict(model=model, provider=provider, temperature=temp, reasoning_effort=effort,
                max_tokens=max_tokens, supported_parameters=sorted(supported))


def request_body(settings, system, user, tool):
    body = dict(model=settings['model'], max_tokens=settings['max_tokens'],
                messages=[dict(role='system', content=system), dict(role='user', content=user)],
                tools=[dict(type='function', function=tool)], tool_choice='required',
                provider=dict(order=[settings['provider']], allow_fallbacks=False,
                              require_parameters=True), usage=dict(include=True))
    if settings['temperature'] is not None:
        body['temperature'] = settings['temperature']
    if settings['reasoning_effort'] is not None:
        body['reasoning'] = dict(effort=settings['reasoning_effort'], exclude=True)
    return body


def call(body, key, gate=None):
    start = time.monotonic()
    result = http_json('/chat/completions', key=key, body=body, gate=gate)
    choice = (result.get('choices') or [{}])[0]
    calls = (choice.get('message') or {}).get('tool_calls') or []
    error, args, name = None, None, None
    if len(calls) != 1:
        error = f'Expected one tool call, received {len(calls)}'
    else:
        fn = calls[0].get('function') or {}
        name = fn.get('name')
        try:
            args = json.loads(fn.get('arguments') or '')
        except (ValueError, TypeError):
            error = 'Invalid tool argument JSON'
    if choice.get('finish_reason') == 'length':
        error = 'Output token limit reached'
    return dict(args=args, tool_name=name, error=error, usage=result.get('usage') or {},
                raw_response=result,
                finish_reason=choice.get('finish_reason'), provider=result.get('provider'),
                response_model=result.get('model'), request_id=result.get('id'),
                elapsed_seconds=round(time.monotonic() - start, 3))
