#!/usr/bin/env python3
"""Remove one explicitly selected session. Docker labels are spoofable."""
import argparse
import json
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from lib.session import cleanup

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    parser.add_argument('--confirm-labels-are-not-ownership', action='store_true')
    args = parser.parse_args()
    try:
        import docker
        errors = cleanup(docker.from_env(timeout=10), args.session)
        print(json.dumps({'session': args.session, 'errors': errors}))
        sys.exit(bool(errors))
    except Exception:
        print(json.dumps({'error': 'invalid session or Docker cleanup failed'}))
        sys.exit(1)
