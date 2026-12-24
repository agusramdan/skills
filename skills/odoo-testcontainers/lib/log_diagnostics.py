"""Bounded diagnostics for log failures and captured error excerpts."""
import re
from pathlib import Path


LOG_READ_MESSAGES = {
    'TIMEOUT': 'Timed out while reading container logs.',
    'TOO_LARGE': 'Container logs exceeded the read limit.',
    'INVALID_FRAME': 'Docker returned an invalid log frame.',
    'TRUNCATED_FRAME': 'Docker returned an incomplete log frame.',
    'HTTP_ERROR': 'Docker returned an HTTP error while reading logs.',
    'CONNECTION_ERROR': 'Connection to Docker failed while reading logs.',
    'READ_ERROR': 'Unable to read container logs.',
}
LOG_FILES = ('odoo.log', 'tests.log', 'selenium.log', 'playwright.log')
EXCERPT_LINES = 5
MAX_LINE_CHARS = 1024
MAX_PATH_CHARS = 512
_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_TRACEBACK = re.compile(r'Traceback \(most recent call last\):')
_FRAME = re.compile(r'^\s*File "([^"\r\n]+)", line ([1-9][0-9]{0,8})(?:,|$)')
_PYTEST_FRAME = re.compile(r'^\s*([^:\r\n]+\.py):([1-9][0-9]{0,8})(?::|\s|$)')
_PYTEST_SECTION = re.compile(r'^\s*=+\s*(?:FAILURES|ERRORS)\s*=+\s*$')
_PYTEST_ERROR = re.compile(r'^\s*_+\s*ERROR\b.*_+\s*$')
_PYTEST_CASE = re.compile(r'^\s*_{3,}.+_{3,}\s*$')
_PYTEST_DETAIL = re.compile(r'^\s*E\s{2,}\S')
_EXCEPTION = re.compile(r'^(?:[A-Za-z_][\w.]*\.)?(?:[A-Za-z_][\w]*?(?:Error|Exception|Exit|Interrupt)|Error|Exception|SystemExit|KeyboardInterrupt)(?::|$)')


def _clean_line(line):
    line = _ANSI.sub('', line)
    return ''.join(ch if ch == '\t' or ch.isprintable() else '?' for ch in line)[:MAX_LINE_CHARS]


def _error_start(line):
    stripped = line.strip()
    return bool(_TRACEBACK.search(line) or _PYTEST_SECTION.match(line) or
                _PYTEST_ERROR.match(line) or re.search(r'\b(?:ERROR|CRITICAL)\b', line) or
                _EXCEPTION.match(stripped) or stripped.startswith('E   ') or
                stripped == 'ODOO_UNIT_COVERAGE_BELOW_THRESHOLD')


def error_context(log, log_file):
    """Return the first error and five available lines from a captured log."""
    if log_file not in LOG_FILES or not isinstance(log, str):
        raise ValueError('invalid log context')
    physical_lines = log.split('\n')
    if physical_lines[-1] == '':
        physical_lines.pop()
    lines = [_clean_line(line.rstrip('\r')) for line in physical_lines]
    if not lines:
        return None
    marker = next((i for i, line in enumerate(lines) if _error_start(line)), None)
    error_start = marker if marker is not None else 0
    excerpt_start = error_start
    if len(lines) - excerpt_start < EXCERPT_LINES:
        excerpt_start = max(0, len(lines) - EXCERPT_LINES)
    context = {'log_file': log_file, 'error_marker_found': marker is not None,
               'log_start_line': error_start + 1,
               'excerpt_start_line': excerpt_start + 1,
               'lines': lines[excerpt_start:excerpt_start + EXCERPT_LINES]}

    end = min(len(lines), error_start + 500)
    seen_case = seen_traceback = False
    for index in range(error_start, end):
        line = lines[index]
        if index > error_start and _PYTEST_SECTION.match(line):
            end = index
            break
        if _PYTEST_CASE.match(line):
            if seen_case:
                end = index
                break
            seen_case = True
        if _TRACEBACK.search(line):
            if seen_traceback:
                end = index
                break
            seen_traceback = True

    frames = []
    seen_traceback = False
    for index in range(error_start, end):
        line = lines[index]
        if _PYTEST_DETAIL.match(line) or _EXCEPTION.match(line.strip()):
            context['detail'], context['detail_line'] = line, index + 1
            break
    for index in range(error_start, end):
        line = lines[index]
        if _TRACEBACK.search(line):
            if seen_traceback and frames:
                break
            seen_traceback = True
        match = _FRAME.match(line) or _PYTEST_FRAME.match(line)
        if match:
            path, number = match.groups()
            if len(path) <= MAX_PATH_CHARS and path.isprintable() and not (path.startswith('<') and path.endswith('>')):
                frames.append((path, int(number)))
        elif frames and _EXCEPTION.match(line.strip()):
            break
    if frames:
        addon_frames = [frame for frame in frames if 'mnt/extra-addons/' in frame[0]]
        context['source_file'], context['source_line'] = (addon_frames or frames)[-1]
    return context


def runner_location(exc):
    """Return the innermost skill source frame without exception values."""
    root = Path(__file__).resolve().parents[1]
    location = None
    tb = exc.__traceback__
    while tb is not None:
        try:
            relative = Path(tb.tb_frame.f_code.co_filename).resolve().relative_to(root)
            name = relative.as_posix()
            if (name.endswith('.py') and len(name) <= MAX_PATH_CHARS and
                    all(part not in ('', '.', '..') for part in relative.parts) and name.isprintable()):
                location = {'file': name, 'line': tb.tb_lineno}
        except (OSError, ValueError):
            pass
        tb = tb.tb_next
    return location


def partial_log_context(exc, log_file):
    """Extract the opt-in bounded prefix retained when a log read failed."""
    partial = getattr(exc, '_odoo_partial_log', None)
    if not isinstance(partial, str) or not partial:
        return None, None
    context = error_context(partial, log_file)
    if context:
        context['log_incomplete'] = True
    return partial, context


def log_read_error(exc, log_file):
    """Classify log-read failures without publishing exception messages."""
    from requests.exceptions import ConnectionError as RequestsConnectionError, HTTPError, Timeout as RequestsTimeout
    from urllib3.exceptions import TimeoutError as UrllibTimeout
    if log_file not in LOG_FILES:
        raise ValueError('invalid log file')
    reason = 'READ_ERROR'
    pending, seen = [exc], set()
    while pending and len(seen) < 32:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (TimeoutError, RequestsTimeout, UrllibTimeout)):
            reason = 'TIMEOUT'
            break
        if isinstance(current, HTTPError):
            reason = 'HTTP_ERROR'
        elif isinstance(current, (ConnectionError, RequestsConnectionError)) and reason == 'READ_ERROR':
            reason = 'CONNECTION_ERROR'
        elif isinstance(current, ValueError):
            reason = {'log limit exceeded': 'TOO_LARGE',
                      'invalid log frame header': 'INVALID_FRAME',
                      'truncated log frame': 'TRUNCATED_FRAME'}.get(str(current), reason)
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        elif not current.__suppress_context__ and current.__context__ is not None:
            pending.append(current.__context__)
    return {'log_file': log_file, 'reason': reason, 'message': LOG_READ_MESSAGES[reason]}
