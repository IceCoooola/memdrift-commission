"""OpenRouter transport and configuration for reproducible experiment runs.

Separate from the historical client so old cache replay remains unchanged.
"""
import hashlib
import json
import os
import subprocess
import time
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
    pass


def http_json(path, key=None, body=None):
    """curl uses the system trust store; no credentials in argv or files.

    No automatic POST retries: a timeout may already have incurred a charge.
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
    try:
        r = subprocess.run(cmd, input=headers, text=True, capture_output=True,
                           env=env, timeout=190)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise APIError(f'{type(exc).__name__}; check OpenRouter activity before retrying') from None
    clean = lambda s: s.replace(key, '[REDACTED]') if key else s
    if r.returncode:
        raise APIError(clean(r.stderr)[:800])
    payload, code = r.stdout.rsplit('\n', 1)
    if not 200 <= int(code) < 300:
        raise APIError(f'HTTP {code}: {clean(payload)[:1200]}')
    try:
        result = json.loads(payload)
    except ValueError:
        raise APIError('Invalid JSON response; check OpenRouter activity before retrying') from None
    if result.get('error'):
        raise APIError(clean(json.dumps(result['error']))[:1200])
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


def call(body, key):
    start = time.monotonic()
    result = http_json('/chat/completions', key=key, body=body)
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
                finish_reason=choice.get('finish_reason'), provider=result.get('provider'),
                response_model=result.get('model'), request_id=result.get('id'),
                elapsed_seconds=round(time.monotonic() - start, 3))
