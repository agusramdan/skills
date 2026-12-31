import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const LOG_FILES = ['odoo.log', 'tests.log', 'selenium.log', 'playwright.log'];
export const EXCERPT_LINES = 5;
export const MAX_LINE_CHARS = 1024;
export const MAX_PATH_CHARS = 512;
export const LOG_READ_MESSAGES = {
  TIMEOUT: 'Connection to Docker timed out while reading logs.',
  CONNECTION_ERROR: 'Connection to Docker failed while reading logs.',
  READ_ERROR: 'Unable to read container logs.',
};

const ansi = /\x1b\[[0-?]*[ -/]*[@-~]/g;
const traceback = /Traceback \(most recent call last\):/;
const frame = /^\s*File "([^"\r\n]+)", line ([1-9][0-9]{0,8})(?:,|$)/;
const pytestFrame = /^\s*([^:\r\n]+\.py):([1-9][0-9]{0,8})(?::|\s|$)/;
const pytestSection = /^\s*=+\s*(?:FAILURES|ERRORS)\s*=+\s*$/;
const pytestError = /^\s*_+\s*ERROR\b.*_+\s*$/;
const pytestCase = /^\s*_{3,}.+_{3,}\s*$/;
const pytestDetail = /^\s*E\s{2,}\S/;
const exceptionLine = /^(?:[A-Za-z_][\w.]*\.)?(?:[A-Za-z_][\w]*?(?:Error|Exception|Exit|Interrupt)|Error|Exception|SystemExit|KeyboardInterrupt)(?::|$)/;

function cleanLine(line) {
  return line.replace(ansi, '').replace(/[^\t\x20-\x7e\u00a0-\uffff]/g, '?').slice(0, MAX_LINE_CHARS);
}

function isErrorStart(line) {
  const stripped = line.trim();
  return traceback.test(line) || pytestSection.test(line) || pytestError.test(line) ||
    /\b(?:ERROR|CRITICAL)\b/.test(line) || exceptionLine.test(stripped) ||
    stripped.startsWith('E   ') || stripped === 'ODOO_UNIT_COVERAGE_BELOW_THRESHOLD';
}

export function errorContext(log, logFile) {
  if (!LOG_FILES.includes(logFile) || typeof log !== 'string') throw new Error('invalid log context');
  const raw = log.split('\n');
  if (raw.at(-1) === '') raw.pop();
  const lines = raw.map((line) => cleanLine(line.replace(/\r$/, '')));
  if (!lines.length) return null;
  const marker = lines.findIndex(isErrorStart);
  const errorStart = marker >= 0 ? marker : 0;
  const excerptStart = lines.length - errorStart < EXCERPT_LINES ? Math.max(0, lines.length - EXCERPT_LINES) : errorStart;
  const result = {
    log_file: logFile, error_marker_found: marker >= 0, log_start_line: errorStart + 1,
    excerpt_start_line: excerptStart + 1, lines: lines.slice(excerptStart, excerptStart + EXCERPT_LINES),
  };
  let end = Math.min(lines.length, errorStart + 500);
  let seenCase = false;
  let seenTraceback = false;
  for (let i = errorStart; i < end; i += 1) {
    const line = lines[i];
    if (i > errorStart && pytestSection.test(line)) { end = i; break; }
    if (pytestCase.test(line)) {
      if (seenCase) { end = i; break; }
      seenCase = true;
    }
    if (traceback.test(line)) {
      if (seenTraceback) { end = i; break; }
      seenTraceback = true;
    }
  }
  const frames = [];
  seenTraceback = false;
  for (let i = errorStart; i < end; i += 1) {
    const line = lines[i];
    if ((pytestDetail.test(line) || exceptionLine.test(line.trim())) && result.detail === undefined) {
      result.detail = line;
      result.detail_line = i + 1;
    }
    if (traceback.test(line)) {
      if (seenTraceback && frames.length) break;
      seenTraceback = true;
    }
    const match = frame.exec(line) ?? pytestFrame.exec(line);
    if (match) {
      const [file, lineNumber] = match.slice(1);
      if (file.length <= MAX_PATH_CHARS && !file.startsWith('<') && !/[\u0000-\u001f]/.test(file)) {
        frames.push([file, Number(lineNumber)]);
      }
    } else if (frames.length && exceptionLine.test(line.trim())) break;
  }
  if (frames.length) {
    const addonFrames = frames.filter(([file]) => file.includes('mnt/extra-addons/'));
    [result.source_file, result.source_line] = (addonFrames.length ? addonFrames : frames).at(-1);
  }
  return result;
}

export function logReadError(error, logFile) {
  if (!LOG_FILES.includes(logFile)) throw new Error('invalid log file');
  const reason = error?.code === 'ETIMEDOUT' ? 'TIMEOUT' : error?.code === 'ECONNRESET' ? 'CONNECTION_ERROR' : 'READ_ERROR';
  return { log_file: logFile, reason, message: LOG_READ_MESSAGES[reason] };
}

export function partialLogContext(error, logFile) {
  const log = typeof error?.partialLog === 'string' ? error.partialLog : '';
  const context = errorContext(log, logFile);
  if (context) context.log_incomplete = true;
  return [log || null, context];
}

export function runnerLocation(error) {
  const stack = String(error?.stack ?? '');
  const root = `${path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')}${path.sep}`;
  let result = null;
  for (const line of stack.split('\n')) {
    const match = /\(?((?:file:\/\/)?[^():]+\.(?:mjs|js)):([1-9][0-9]*)\)?/.exec(line);
    if (!match) continue;
    let file = match[1].replace(/^file:\/\//, '');
    try { file = decodeURIComponent(file); } catch {}
    const relative = file.startsWith(root) ? file.slice(root.length) : '';
    if (relative && relative.length <= MAX_PATH_CHARS && !relative.split('/').some((part) => ['.', '..'].includes(part))) {
      result = { file: relative, line: Number(match[2]) };
    }
  }
  return result;
}
