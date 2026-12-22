"""Public JSON CLI for the text-only, owner-approved Hermes campaign."""

import argparse
import json
from pathlib import Path
import re
import sys

from . import supervisor
from .config import ConfigError
from .planner import compile_plan
from .process import WORKER_CODES, WorkerError, call_worker, check_interrupted, coordinator_signals


class UsageError(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostics may echo arbitrary argument values.
        raise UsageError from None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)


def _digest(value):
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise argparse.ArgumentTypeError("expected a lowercase SHA-256 digest")
    return value


def _parser():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, summary in (
        ('plan', 'summarize the pinned task snapshot offline'),
        ('doctor', 'locally resolve the actual route and produce an approval digest; no inference'),
        ('run', 'start a new approved campaign and run the researcher'),
        ('accept', 'accept an artifact by its exact SHA-256'),
        ('resume', 're-resolve and run the reviewer after research acceptance'),
        ('status', 'read local campaign state without a worker'),
    ):
        command = commands.add_parser(name, help=summary, description=summary)
        if name in ('plan', 'doctor', 'run'):
            command.add_argument('--team', type=Path, required=True)
        if name in ('doctor', 'run', 'resume'):
            command.add_argument('--hermes-python', default=sys.executable,
                                 help='trusted Hermes interpreter (default: current Python)')
        if name == 'run':
            command.add_argument('--output', type=Path, required=True, metavar='NEW_DIR')
            command.add_argument('--approve-plan', type=_digest, required=True, metavar='DIGEST')
        if name in ('accept', 'resume', 'status'):
            command.add_argument('--run', type=Path, required=True, metavar='RUN_DIR')
        if name == 'accept':
            command.add_argument('--role', required=True)
            command.add_argument('--sha256', type=_digest, required=True)
    return parser


def _summary(plan):
    return {'plan_digest': plan['plan_digest'], 'driver': plan['driver'],
            'adapter_contract': plan['adapter_contract'], 'requested_routes': plan['routes'],
            'role_order': plan['role_order'],
            'roles': {role: {k: spec[k] for k in ('route_ref', 'depends_on', 'input_refs', 'output_contract', 'tool_policy_ref', 'skills')}
                      for role, spec in plan['roles'].items()},
            'limits': plan['limits'], 'data_policy': plan['data_policy']}


def _resolve(plan, runtime_python, timeout, resolver):
    check_interrupted()
    ref, spec = next(iter(plan['routes'].items()))
    result = resolver({'action': 'resolve', 'route': spec}, runtime_python=runtime_python,
                      timeout=min(timeout, 30) if timeout is not None else 30, max_stdout_bytes=65536)
    check_interrupted()
    if (not isinstance(result, dict) or result.get('ok') is not True or
            result.keys() - {'ok', 'route', 'runtime_identity', '_process'}):
        raise supervisor.RunError('RESOLUTION_PROTOCOL')
    return supervisor.bind_plan(plan, {ref: result.get('route')}, result.get('runtime_identity'))


_MESSAGES = {
    'USAGE': 'Invalid arguments. See --help or COMMAND --help. The v1 --role launcher is not supported.',
    'INVALID_TEAM': 'Invalid v2 team file or task snapshot. Check the local files and the documented schema.',
    'APPROVAL_MISMATCH': 'Current tasks, resolved route, credentials or runtime differ from the approved digest. Review doctor and approve again.',
    'APPROVAL_DRIFT': 'The current route, credential scope or runtime differs from this approved run. Restore the original approved configuration or create a new approved run.',
    'UNSUPPORTED_BUILD': 'Use the supported Linux Hermes 0.22.2 d923a5eb interpreter via --hermes-python.',
    'UNSUPPORTED_API_MODE': 'Use a configured Chat Completions provider; Codex and Responses are not supported.',
    'UNSUPPORTED_PROVIDER': 'Configure an exact named Chat Completions provider using plain bearer auth.',
    'UNSUPPORTED_REASONING': 'Use omit or unconfigured inherit; explicit reasoning overrides are not supported.',
    'UNSUPPORTED_MODEL': 'Use a literal model ID, not an alias.',
    'UNSAFE_ENDPOINT': 'Use the configured HTTPS endpoint without credentials, query or fragment.',
    'AUTH_UNAVAILABLE': 'Configure usable scoped credentials for the exact provider in the active profile.',
    'ATTEMPT_INTERRUPTED': 'The previous attempt did not finish durably. It will not be replayed.',
    'INTERRUPTED': 'The coordinator was interrupted. Inspect the stored run status before proceeding.',
    'CAMPAIGN_EXPIRED': 'The approved campaign deadline has passed; no further inference is allowed.',
    'OUTPUT_EXISTS': 'Choose a new output directory.',
    'UNSAFE_OR_MISSING_OUTPUT_PARENT': 'Use an existing output parent without symlink components.',
    'WORKER_START': 'Unable to start the selected trusted Hermes interpreter.',
    'RUN_BUSY': 'Another command currently owns this campaign lock.',
    'RESUME_REVIEW_ONLY': 'Resume only runs an approved reviewer, after research acceptance.',
    'ROLE_NOT_AWAITING_ACCEPTANCE': 'This role does not currently have an artifact awaiting acceptance.',
    'ARTIFACT_MISMATCH': 'The artifact does not match the recorded SHA-256 or is not a safe local file.',
    'ROUTE_MISMATCH': 'The route does not match the configured or approved route. Review doctor before a new run.',
}


def _emit(value):
    check_interrupted()
    print(json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True))


def _failure(code, state=None):
    result = {'ok': False, 'error': {'code': code, 'message': _MESSAGES.get(code, 'The operation did not complete safely.')}}
    if state is not None:
        result.update(state)
    _emit(result)
    return 2 if code == 'USAGE' else 1


def main(argv=None, *, resolver=call_worker, worker=call_worker):
    try:
        with coordinator_signals():
            return _main(argv, resolver=resolver, worker=worker)
    except KeyboardInterrupt:
        return _failure('INTERRUPTED')


def _main(argv, *, resolver, worker):
    try:
        args = _parser().parse_args(argv)
        check_interrupted()
        command = args.command
        if command in ('plan', 'doctor', 'run'):
            plan = compile_plan(args.team)
            if command == 'plan':
                _emit({'ok': True, 'offline': True, **_summary(plan)})
                return 0
            binding = _resolve(plan, args.hermes_python, None, resolver)
            if command == 'doctor':
                _emit({'ok': True, 'offline': False, **_summary(plan),
                       'resolved_route': next(iter(binding['resolved_routes'].values())),
                       'runtime_identity': binding['runtime_identity'], 'approval_digest': binding['approval_digest']})
                return 0
            supervisor.create_run(binding, args.output, args.approve_plan)
            state = supervisor.advance(args.output, worker=worker, runtime_python=args.hermes_python)
        elif command == 'resume':
            state = supervisor.advance(args.run, worker=worker, runtime_python=args.hermes_python, resume=True,
                                       resolve=lambda plan, python, timeout: _resolve(plan, python, timeout, resolver))
        elif command == 'accept':
            state = supervisor.accept(args.run, args.role, args.sha256)
        else:
            state = supervisor.status(args.run)
        if state['status'] == 'failed' and command != 'status':
            code = next(entry['error_code'] for entry in state['roles'].values() if entry['status'] == 'failed')
            return _failure(code, state)
        _emit({'ok': True, **state})
        return 0
    except UsageError:
        return _failure('USAGE')
    except ConfigError:
        return _failure('INVALID_TEAM')
    except WorkerError as exc:
        return _failure(exc.code if isinstance(exc.code, str) and exc.code in WORKER_CODES else 'WORKER_FAILED')
    except supervisor.RunError as exc:
        code = str(exc)
        safe = re.fullmatch(r'(?:STATE|APPROVAL|ARTIFACT|UNSAFE|OUTPUT|ATTEMPT|RUN|RESUME|RESOLUTION|CAMPAIGN|ROLE)_[A-Z_]{1,48}', code)
        return _failure(code if safe else 'RUN_BLOCKED')
    except (OSError, ValueError, RecursionError, OverflowError):
        return _failure('LOCAL_ERROR')


if __name__ == '__main__':
    sys.exit(main())
