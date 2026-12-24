#!/usr/bin/env python3
"""List labeled resources; labels can be spoofed by Docker users."""
import json
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from lib.session import describe, resources

if __name__ == '__main__':
    try:
        import docker
        print(json.dumps(describe(resources(docker.from_env(timeout=10)))))
    except Exception:
        print(json.dumps({'error': 'Docker resource listing failed'}))
        sys.exit(1)
