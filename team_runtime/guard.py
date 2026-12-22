"""Process-local, one-shot network gate. Only install in a disposable worker."""
import json
import os
import re
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

from .config import _pairs, _invalid_constant

TOKEN_CAP = 4096


class Denied(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def endpoint(value, fixture=False):
    """Only a literal loopback fixture OR a restricted, unambiguous HTTPS URL."""
    try:
        if not re.fullmatch(r'[A-Za-z0-9._~:/-]{1,2048}', value):
            raise ValueError
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if (not host or url.netloc.endswith(':') or port == 0 or '//' in url.path
                or set(url.path.split('/')) & {'.', '..'}):
            raise ValueError
        if fixture is True:
            if url.scheme != 'http' or host != '127.0.0.1' or not port:
                raise ValueError
        elif url.scheme != 'https':
            raise ValueError
        authority = host if port in (None, 443) and not fixture else f'{host}:{port}'
        return f'{url.scheme}://{authority}{url.path.removesuffix("/")}'
    except (TypeError, ValueError):
        raise Denied('UNSAFE_ENDPOINT', 'Use an HTTPS provider URL without credentials, query or fragment.') from None


def _bound_response(response, output_limit, gate):
    """Install before HTTPX's decoder, Response.read() and SDK error parsing."""
    import httpx

    limit = 4 * output_limit + 65536
    raw = response.stream

    def reject(code='OUTPUT_LIMIT'):
        # The SDK may translate transport exceptions into APIConnectionError.
        gate.response_error = Denied(code, 'Response exceeds the wire limit or uses unsupported encoding.')
        raise gate.response_error

    class BoundedStream(httpx.SyncByteStream):
        def __iter__(self):
            remaining = limit
            try:
                for block in raw:
                    remaining -= len(block)
                    if remaining < 0:
                        reject()
                    yield block
            except BaseException:
                response.close()
                raise

        def close(self):
            raw.close()

    try:
        headers = response.headers
        if headers.get('content-encoding', 'identity').strip().lower() != 'identity':
            reject('INVALID_RESPONSE')
        length = headers.get('content-length')
        if length is not None:
            if not re.fullmatch('[0-9]{1,20}', length) or 'transfer-encoding' in headers:
                reject('INVALID_RESPONSE')
            if int(length) > limit:
                reject()
        response.stream = BoundedStream()
        return response
    except BaseException:
        response.close()
        raise


class Guard:
    def __init__(self, parent_pid, deadline_ns):
        self.parent_pid = parent_pid
        self.deadline_ns = deadline_ns
        self.local = threading.local()
        self.requests = 0
        self.reasoning = None
        self.response_error = None
        self.inherit = False
        self.denied = False
        self._attempt = threading.Lock()
        self._installed = False
        sys.addaudithook(self._audit)
        # A previous hook can silently veto installation by raising RuntimeError.
        sys.audit('team_runtime.guard.probe', self)
        if not self._installed:
            raise Denied('GUARD_DENIED', 'The worker audit hook is unavailable.')

    def _check_lifecycle(self):
        if os.getppid() != self.parent_pid:
            self.denied = True
            raise PermissionError
        if time.monotonic_ns() >= self.deadline_ns:
            self.denied = True
            # Preserve the specific error across SDK exception translation.
            self.response_error = Denied('WORKER_TIMEOUT', 'Worker deadline expired.')
            raise self.response_error

    def _audit(self, event, args):
        if event == 'team_runtime.guard.probe' and args == (self,):
            self._installed = True
        elif event == 'socket.getaddrinfo':
            if args[:2] != getattr(self.local, 'target', None):
                raise PermissionError
            self._check_lifecycle()
        elif event == 'socket.connect':
            if args[1][:2] not in getattr(self.local, 'allowed', ()):
                raise PermissionError
            self._check_lifecycle()
        elif event in ('socket.sendto', 'socket.sendmsg', 'socket.gethostbyname',
                       'socket.gethostbyaddr', 'socket.getnameinfo', 'subprocess.Popen',
                       'os.system', 'os.exec', 'os.posix_spawn', 'os.fork', 'os.forkpty'):
            raise PermissionError

    def check(self, request, route, prompt, key):
        url = route['base_url'] + '/chat/completions'
        body = json.loads(request.content.decode('utf-8'), object_pairs_hook=_pairs,
                          parse_constant=_invalid_constant)
        cap, = [body[k] for k in ('max_tokens', 'max_completion_tokens') if k in body]
        if self.inherit and body.get('reasoning_effort') == 'medium':
            self.reasoning = body.pop('reasoning_effort')
        return (request.method == 'POST' and str(request.url) == url
                and request.headers['host'] == urlsplit(url).netloc
                and request.headers['authorization'] == 'Bearer ' + key
                and type(cap) is int and cap == TOKEN_CAP
                and body['model'] == route['model']
                and body['messages'] == [{'role': 'user', 'content': prompt}]
                and body.get('stream', False) is False
                and not body.keys() - {'model', 'messages', 'max_tokens',
                                       'max_completion_tokens', 'stream'})

    def http_client(self, route, prompt, key, output_limit):
        import httpx
        url = urlsplit(route['base_url'])
        target = (url.hostname, url.port or (443 if url.scheme == 'https' else 80))
        gate = self

        class Transport(httpx.HTTPTransport):
            def handle_request(self, request):
                # Consume the only attempt *before* checking. A swallowed check
                # exception cannot turn a subsequent transport retry into a send.
                gate.denied = True
                if not gate._attempt.acquire(blocking=False) or gate.check(request, route, prompt, key) is not True:
                    raise PermissionError
                # Send exactly the bytes checked, no SDK routing headers, proxy or alternate stream.
                wire = httpx.Request('POST', request.url, content=request.content,
                                     headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
                                              'Accept-Encoding': 'identity'},
                                     extensions={'timeout': request.extensions['timeout']})
                gate._check_lifecycle()
                gate.local.target = target
                try:
                    addrs = socket.getaddrinfo(*target, type=socket.SOCK_STREAM)
                    gate.local.allowed = {addr[:2] for *_, addr in addrs}
                    gate._check_lifecycle()
                    gate.denied = False
                    gate.requests += 1
                    response = super().handle_request(wire)
                finally:
                    gate.local.__dict__.clear()
                return _bound_response(response, output_limit, gate)

        return httpx.Client(transport=Transport(trust_env=False), trust_env=False)
