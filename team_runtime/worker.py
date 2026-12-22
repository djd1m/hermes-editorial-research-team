"""One trusted, single-use Hermes host process. Never call in a coordinator."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import time
from . import config
from .guard import Guard, Denied, TOKEN_CAP, endpoint


def _bind_parent():
    """Arm in the child, before reading stdin. A dead coordinator cannot be replaced by a reaper."""
    failure = Denied('GUARD_DENIED', 'Worker lifecycle protection unavailable.')
    parent = os.environ.get('HERMES_TEAM_PARENT_PID', '')
    deadline = os.environ.get('HERMES_TEAM_DEADLINE_NS', '')
    if (sys.platform != 'linux' or not re.fullmatch('[1-9][0-9]{0,9}', parent)
            or not re.fullmatch('[1-9][0-9]{0,18}', deadline)):
        raise failure
    try:
        import ctypes
        prctl = ctypes.CDLL(None).prctl
        PR_SET_PDEATHSIG, PR_GET_PDEATHSIG = 1, 2
        armed = ctypes.c_int()
        if (os.getppid() != int(parent)
                or prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0
                or prctl(PR_GET_PDEATHSIG, ctypes.byref(armed), 0, 0, 0) != 0
                or armed.value != signal.SIGKILL or os.getppid() != int(parent)):
            raise failure
    except (ImportError, OSError, AttributeError):
        raise failure from None
    if time.monotonic_ns() >= int(deadline):
        raise Denied('WORKER_TIMEOUT', 'Worker deadline expired.')
    return int(parent), int(deadline)


def _read_input(stream):
    limit = 4 * 1024 * 1024
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise Denied('INPUT_LIMIT', 'Worker input exceeds 4 MiB.')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=config._pairs,
                          parse_constant=config._invalid_constant)
    except (ValueError, RecursionError):
        raise Denied('INVALID_REQUEST', 'Expected one strict UTF-8 JSON object.') from None


def _validate_input(data):
    """Use the planner's closed schema before touching Hermes or installing the audit hook."""
    try:
        action = data.get('action') if isinstance(data, dict) else None
        if action not in ('resolve', 'run'):
            raise ValueError
        fields = {'action', 'route'}
        if action == 'run':
            fields.update(('expected_route', 'prompt', 'role_id', 'limits'))
        config._keys(data, fields, 'worker', {'test_mode'})
        fixture = data.get('test_mode', False)
        if type(fixture) is not bool:
            raise ValueError
        spec = data['route']
        config._validate_route(spec)
        if spec['mode'] == 'named':
            endpoint(spec['expected_base_url'], fixture)
        if spec['reasoning']['mode'] not in ('inherit', 'omit'):
            raise Denied('UNSUPPORTED_REASONING', 'Use omit or unconfigured inherit.')
        if action == 'resolve':
            return

        role, prompt = data['role_id'], data['prompt']
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', role)
                or not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 2 << 20
                or config._unsafe_char(prompt, allowed='\t\n\r')):
            raise ValueError
        limits = data['limits']
        config._keys(limits, config._LIMITS, 'limits')
        for field, maximum in config._LIMITS.items():
            if type(limits[field]) is not int or not 1 <= limits[field] <= maximum:
                raise ValueError
        if limits['attempt_wall_seconds'] > limits['campaign_wall_seconds']:
            raise ValueError
        route = data['expected_route']
        config._keys(route, {'provider', 'provider_ref', 'base_url', 'model', 'api_mode',
                             'auth_scope_fingerprint'}, 'expected_route')
        if (route['provider'] != 'custom' or endpoint(route['base_url'], fixture) != route['base_url']
                or not re.fullmatch('[0-9a-f]{64}', route['auth_scope_fingerprint'])):
            raise ValueError
        config._validate_route(dict(mode='named', provider_ref=route['provider_ref'], model=route['model'],
                                    expected_base_url=route['base_url'], expected_api_mode=route['api_mode'],
                                    fallback={'mode': 'deny'}))
    except (TypeError, ValueError):
        raise Denied('INVALID_REQUEST', 'Check the worker action, route spec, prompt, role and limits.') from None


def _answer(response, limit):
    choice, = response.choices
    message = choice.message
    if message.tool_calls or message.function_call or choice.finish_reason in ('tool_calls', 'function_call'):
        raise Denied('TOOLS_DENIED', 'Only a text reply is allowed.')
    text = message.content
    if (choice.finish_reason != 'stop' or message.role != 'assistant' or message.refusal
            or not isinstance(text, str) or not text.strip()):
        raise Denied('INVALID_RESPONSE', 'Expected a complete assistant text reply.')
    if len(text.encode()) > limit:
        raise Denied('OUTPUT_LIMIT', 'Reply exceeds the role byte limit.')
    return text


COMMIT = 'd923a5eb487a17c0a68801bba9ef0f56c81040a8'


def _check_build():
    try:
        import hermes_cli
        stamp = Path(hermes_cli.__file__).resolve().parents[1] / 'install-stamp.json'
        installed = json.loads(stamp.read_text())
        if (sys.platform == 'linux' and hermes_cli.__release_date__ == '2026.9.24'
                and installed['baseVersion'] == '0.22.2' and installed['commit'] == COMMIT):
            return
    except (ImportError, OSError, ValueError, KeyError, AttributeError):
        pass
    raise Denied('UNSUPPORTED_BUILD', 'Use the Linux Hermes 0.22.2 d923a5eb interpreter.')


def _run(data, parent_pid, deadline_ns):
    _validate_input(data)
    if data.get('test_mode') and (not os.environ.get('HOME') or os.environ.get('HERMES_HOME') != os.environ['HOME']):
        raise Denied('AUTH_UNAVAILABLE', 'Use a synthetic fixture home.')
    guard = Guard(parent_pid, deadline_ns)
    _check_build()
    from hermes_constants import get_hermes_home
    profile = get_hermes_home()
    with tempfile.TemporaryDirectory() as home:
        os.environ['HERMES_HOME'] = home
        return _dispatch(data, guard, profile)


def _resolve(cfg, spec, fixture):
    from hermes_cli import runtime_provider as rp
    from hermes_cli.providers import custom_provider_slug
    from hermes_cli.runtime_provider_custom import _get_named_custom_provider
    named = spec['mode'] == 'named'
    defaults = cfg.get('model', {}) if not named else {}
    ref = spec['provider_ref'] if named else defaults.get('provider', '')
    model = spec['model'] if named else defaults.get('default', '')
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,255}', model)
            or model.lower() == 'auto' or model.lower().startswith('moa:')
            or model in (cfg.get('model_aliases') or {})):
        raise Denied('UNSUPPORTED_MODEL', 'Select a literal model ID, not an alias.')
    mode_error = Denied('UNSUPPORTED_API_MODE', 'Select a Chat Completions route; Responses/Codex is unsupported.')
    canonical = not named and ref.startswith('custom:')
    key = ref.removeprefix('custom:') if canonical else ref
    if key.lower() in ('openai-codex', 'codex'):
        raise mode_error
    entry = _get_named_custom_provider(ref, config=cfg, resolve_credentials=False)
    if (not entry or key != (entry.get('provider_key') or entry['name'])
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.: -]{0,127}', ref)
            or key.lower() in ('auto', 'custom')):
        raise Denied('UNSUPPORTED_PROVIDER', 'Configure a named Chat Completions provider.')
    providers = cfg.get('providers', {})
    raw = providers.get(key)
    if canonical:
        # Keep the saved slug for approval and auth. Never infer a key from a display alias
        # or use a legacy fallback when the exact keyed entry is disabled or absent.
        matches = [k for k in providers if custom_provider_slug('', k) == ref]
        if (matches != [key] or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]*', key)
                or entry != _get_named_custom_provider(ref, config={'providers': {key: raw}},
                                                       resolve_credentials=False)):
            raise Denied('UNSUPPORTED_PROVIDER', 'Select a unique canonical provider key.')
    elif raw is None:
        raw, = [e for e in cfg['custom_providers'] if e.get('name') == ref]
    if any(raw.get(k) for k in ('key_cmd', 'extra_headers', 'extra_body', 'request_overrides', 'default_headers')):
        raise Denied('UNSUPPORTED_PROVIDER', 'Use a plain bearer provider without custom headers or commands.')
    models = raw.get('models')
    overrides = models.get(model) if isinstance(models, dict) else None
    settings = (defaults, raw, overrides if isinstance(overrides, dict) else {})
    for source in settings:
        for field in ('api_mode', 'transport'):
            if field in source and rp._parse_api_mode(source[field]) != 'chat_completions':
                raise mode_error
    if spec['reasoning']['mode'] == 'inherit':
        for source in (*settings, cfg.get('agent') or {}):
            if (source.get('reasoning_overrides') or any(source.get(field) not in ('', None)
                    for field in ('reasoning_effort', 'reasoning', 'thinking'))):
                raise Denied('UNSUPPORTED_REASONING', 'No verified vendor override. Use omit or unconfigured inherit.')
    url = endpoint(entry['base_url'], fixture)
    mode = entry.get('api_mode') or rp._detect_api_mode_for_url(url) or 'chat_completions'
    if mode != 'chat_completions' or (named and spec['expected_api_mode'] != mode):
        raise mode_error
    asserted = spec['expected_base_url'] if named else defaults.get('base_url') or url
    if endpoint(asserted, fixture) != url:
        raise Denied('ROUTE_MISMATCH', 'The configured provider URL differs from the expected route.')
    return dict(provider_ref=ref, model=model, provider='custom', base_url=url, api_mode=mode), entry


def _auth(profile, cfg, route, entry, fixture):
    from agent import secret_scope
    from hermes_cli.auth import has_usable_secret
    from hermes_cli.runtime_provider_custom import _get_named_custom_provider
    unavailable = Denied('AUTH_UNAVAILABLE', 'Configure key_env for this provider and a usable key in the profile .env.')
    name = entry.get('key_env', '')
    if (not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,127}', name) or entry.get('api_key')
            or secret_scope._is_global_env(name)):
        raise unavailable
    if fixture:
        if (profile != Path.home() or name != 'FIXTURE_AUTH'
                or os.environ.get(name) not in ('synthetic-only', 'another-synthetic-key')):
            raise unavailable
        value = os.environ[name]
    else:
        # No process-env fallback, managed overlays, external sources or refresh.
        try:
            text = config._read_local_text(profile.resolve() / '.env', 'profile key file')
        except config.ConfigError:
            raise unavailable from None
        value = secret_scope._parse_env_text(text.removeprefix('\ufeff')).get(name, '').strip()
    if not has_usable_secret(value) or not re.fullmatch(r'[!-~]{1,8192}', value):
        raise unavailable
    token = secret_scope.set_secret_scope({name: value}, profile_home=str(profile))
    try:
        resolved = _get_named_custom_provider(route['provider_ref'], config=cfg)
        if not resolved or resolved['base_url'] != entry['base_url']:
            raise unavailable
        key = resolved.get('api_key') or secret_scope.get_secret_str(name)
        if key != value:
            raise unavailable
        return key
    finally:
        secret_scope.reset_secret_scope(token)


def _dispatch(data, guard, profile):
    from hermes_cli.config import read_user_config_raw
    # Even load_config_readonly() seeds directories and writes last-good backups.
    cfg = read_user_config_raw(profile / 'config.yaml')
    fixture = data.get('test_mode') is True
    route, entry = _resolve(cfg, data['route'], fixture)
    key = _auth(profile, cfg, route, entry, fixture)
    if any(key in field for field in route.values()):
        raise Denied('AUTH_UNAVAILABLE', 'Use a route without embedded credentials.')
    scope = ['hermes-team-auth-v1', str(profile.resolve()), route['provider_ref'],
             route['base_url'], entry['key_env']]
    route['auth_scope_fingerprint'] = hmac.new(key.encode(), json.dumps(scope).encode(), 'sha256').hexdigest()
    if data['action'] == 'resolve':
        digest = hashlib.sha256()
        for module in ('worker.py', 'guard.py', 'config.py'):
            digest.update(Path(__file__).with_name(module).read_bytes())
        stamp = dict(adapter='guarded-hermes-v1', adapter_sha256=digest.hexdigest(), hermes='0.22.2',
                     commit=COMMIT, platform=sys.platform, python=sys.version.split()[0])
        return dict(ok=True, route=route, runtime_identity=stamp)
    if data['action'] != 'run' or data.get('expected_route') != route:
        raise Denied('ROUTE_MISMATCH', 'Re-resolve the route and seek owner approval.')
    return _infer(data, guard, route, key)


def _infer(data, guard, route, key):
        from hermes_cli import env_loader, plugins
        env_loader.load_hermes_dotenv = lambda **kwargs: []
        plugins.discover_plugins = lambda *args, **kwargs: None
        from run_agent import AIAgent
        from agent import agent_init
        from agent.chat_completion_helpers import direct_api_call

        def no_tools(agent, *_):
            agent.tools, agent.valid_tool_names = [], set()

        agent_init._load_tools = no_tools
        limits = data['limits']
        guard.inherit = data['route'].get('reasoning', {'mode': 'inherit'}) == {'mode': 'inherit'}
        class TextAgent(AIAgent):
            def _create_openai_client(self, client_kwargs, *, reason, shared):
                if reason == 'chat_completion_request' and not shared:
                    http = guard.http_client(route, data['prompt'], key, limits['max_output_bytes_per_role'])
                    client_kwargs = dict(client_kwargs, http_client=http, max_retries=0)
                return super()._create_openai_client(client_kwargs, reason=reason, shared=shared)

        agent = TextAgent(provider=route['provider'], requested_provider=route['provider_ref'], base_url=route['base_url'],
                        api_mode=route['api_mode'], model=route['model'], api_key=key,
                        skip_memory=True, skip_context_files=True, skip_background_review=True,
                        save_trajectories=False, session_db=None, enabled_toolsets=[],
                        quiet_mode=True, fallback_model=[], capabilities={'vision': False},
                        max_iterations=1, max_tokens=TOKEN_CAP,
                        run_budget_seconds=limits['attempt_wall_seconds'])
        try:
            request = agent._build_api_kwargs([{'role': 'user', 'content': data['prompt']}], [])
            if not guard.inherit:
                for params in (request, request.get('extra_body', {})):
                    params.pop('reasoning_effort', None)
            try:
                response = direct_api_call(agent, request)
            except Exception:
                if guard.response_error:
                    raise guard.response_error from None
                if guard.denied:
                    raise Denied('GUARD_DENIED', 'Request failed transport checks.') from None
                raise
            if guard.denied or guard.response_error or guard.requests != 1 or agent.tools:
                raise Denied('GUARD_DENIED', 'Request failed transport checks.')
            text = _answer(response, limits['max_output_bytes_per_role'])
            if key in text or key in agent.session_id:
                raise Denied('INVALID_RESPONSE', 'Reply contains authentication material.')
            return dict(ok=True, text=text, route=route,
                        evidence={'tools': agent.tools, 'http_requests': guard.requests,
                                  'observed_reasoning': guard.reasoning}, session_id=agent.session_id)
        finally:
            agent.close()


def main():
    out = os.dup(1)
    with open(os.devnull, 'wb') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    try:
        parent_pid, deadline_ns = _bind_parent()
        result = _run(_read_input(sys.stdin.buffer), parent_pid, deadline_ns)
    except Denied as exc:
        result = dict(ok=False, error={'code': exc.code, 'message': exc.message})
    except BaseException:
        result = dict(ok=False, error={'code': 'WORKER_FAILED', 'message': 'Hermes worker failed.'})
    with os.fdopen(out, 'w') as stream:
        print(json.dumps(result), file=stream)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
