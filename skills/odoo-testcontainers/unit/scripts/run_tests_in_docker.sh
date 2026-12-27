#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage: run_tests_in_docker.sh [OPTIONS] [--addon PATH]

Run isolated unit tests from the repository root using a Docker image.
  --odoo-version VERSION    Odoo major version 13-20 (default: 13)
  --dockerfile FILE         Use this Dockerfile instead of the default
  --build-context DIR       Build context (default: repository root, or the
                            parent directory of an explicitly selected Dockerfile)
  --base-image IMAGE        Override ODOO_BASE_IMAGE in a compatible Dockerfile
  --host-repo PATH          Repository path as seen by the Docker daemon
  --python-version X.Y.Z    Require this exact Python version in the image
  --pythonpath PATHS        PYTHONPATH to pass inside the container
  --coverage                Measure addon source coverage
  --coverage-min PERCENT    Minimum coverage percentage (requires --coverage)
  --addon PATH              Run one addon's tests/unit directory
  --help                    Show this help

Environment alternatives: ODOO_UNIT_TEST_ODOO_VERSION,
ODOO_UNIT_TEST_DOCKERFILE, ODOO_UNIT_TEST_BUILD_CONTEXT, ODOO_UNIT_TEST_BASE_IMAGE,
ODOO_UNIT_TEST_HOST_REPO, ODOO_UNIT_TEST_PYTHON_VERSION,
ODOO_UNIT_TEST_PYTHONPATH and ODOO_UNIT_TEST_IMAGE.
EOF
}

fail() { printf '%s\n' "$*" >&2; exit 2; }

REPO_DIR=$(pwd -P)
INSTALLED_SKILL_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd -P)
PROJECT_SKILL_DIR=$REPO_DIR/.agents/skills/odoo-testcontainers
if [ -f "$PROJECT_SKILL_DIR/unit/scripts/run_tests.py" ]; then
    SKILL_DIR=$PROJECT_SKILL_DIR
    GLOBAL_SKILL=0
else
    SKILL_DIR=$INSTALLED_SKILL_DIR
    GLOBAL_SKILL=1
fi
ODOO_VERSION=${ODOO_UNIT_TEST_ODOO_VERSION:-13}
DOCKERFILE=${ODOO_UNIT_TEST_DOCKERFILE:-}
BUILD_CONTEXT=${ODOO_UNIT_TEST_BUILD_CONTEXT:-}
BASE_IMAGE=${ODOO_UNIT_TEST_BASE_IMAGE:-}
HOST_REPO=${ODOO_UNIT_TEST_HOST_REPO:-}
EXPECTED_PYTHON=${ODOO_UNIT_TEST_PYTHON_VERSION:-}
CONTAINER_PYTHONPATH=${ODOO_UNIT_TEST_PYTHONPATH:-}
ADDON=
COVERAGE=
COVERAGE_MIN=

while [ "$#" -gt 0 ]; do
    case "$1" in
        --odoo-version|--dockerfile|--build-context|--base-image|--host-repo|--python-version|--pythonpath|--coverage-min|--addon)
            [ "$#" -ge 2 ] && [ -n "$2" ] || fail "Missing value for $1"
            case "$1" in
                --odoo-version) ODOO_VERSION=$2 ;;
                --dockerfile) DOCKERFILE=$2 ;;
                --build-context) BUILD_CONTEXT=$2 ;;
                --base-image) BASE_IMAGE=$2 ;;
                --host-repo) HOST_REPO=$2 ;;
                --python-version) EXPECTED_PYTHON=$2 ;;
                --pythonpath) CONTAINER_PYTHONPATH=$2 ;;
                --coverage-min) COVERAGE_MIN=$2 ;;
                --addon) ADDON=$2 ;;
            esac
            shift 2 ;;
        --coverage) COVERAGE=1; shift ;;
        --help|-h) usage; exit 0 ;;
        *) fail "Unknown option: $1. Use --help for usage." ;;
    esac
done

case "$ODOO_VERSION" in
    13|14|15|16|17|18|19|20) ;;
    *) fail 'Odoo version must be a major version from 13 through 20.' ;;
esac
[ -z "$COVERAGE_MIN" ] || [ -n "$COVERAGE" ] || fail '--coverage-min requires --coverage.'
[ -z "$COVERAGE" ] || [ -n "$ADDON" ] || fail '--coverage requires --addon PATH.'

RUNNER="$SKILL_DIR/unit/scripts/run_tests.py"
[ -f "$RUNNER" ] || fail 'The installed odoo-testcontainers unit runner is missing.'

CONTAINER_ADDON=
if [ -n "$ADDON" ]; then
    ADDON_DIR=$(CDPATH= cd -- "$ADDON" 2>/dev/null && pwd -P) || fail "Addon directory does not exist: $ADDON"
    case "$ADDON_DIR" in
        "$REPO_DIR/"*) CONTAINER_ADDON=/workspace/${ADDON_DIR#"$REPO_DIR"/} ;;
        *) fail 'Addon must be inside the current repository.' ;;
    esac
    [ -d "$ADDON_DIR/tests/unit" ] || fail "Unit test directory does not exist: $ADDON_DIR/tests/unit"
fi

DEFAULT_SKILL_BUILD=
if [ -n "$DOCKERFILE" ]; then
    [ "$GLOBAL_SKILL" -eq 0 ] || fail 'For a global install with a custom Dockerfile, use scripts/run_test.sh --mode unit.'
    case "$DOCKERFILE" in /*) ;; *) DOCKERFILE=$REPO_DIR/$DOCKERFILE ;; esac
    [ -f "$DOCKERFILE" ] || fail "Dockerfile does not exist: $DOCKERFILE"
    DOCKERFILE_DIR=$(CDPATH= cd -- "$(dirname -- "$DOCKERFILE")" && pwd -P)
    DOCKERFILE=$DOCKERFILE_DIR/$(basename -- "$DOCKERFILE")
    : "${BUILD_CONTEXT:=$DOCKERFILE_DIR}"
else
    DOCKERFILE=$SKILL_DIR/dockerfiles/$ODOO_VERSION/Dockerfile
    [ -f "$DOCKERFILE" ] || fail 'No shared Odoo Dockerfile found. Supply --dockerfile.'
    : "${BUILD_CONTEXT:=$REPO_DIR}"
    DEFAULT_SKILL_BUILD=1
fi
BUILD_CONTEXT=$(CDPATH= cd -- "$BUILD_CONTEXT" 2>/dev/null && pwd -P) || fail 'Build context does not exist.'

CONTAINER_RUNNER=/workspace/.agents/skills/odoo-testcontainers/unit/scripts/run_tests.py
if [ "$GLOBAL_SKILL" -eq 1 ]; then
    [ "$DEFAULT_SKILL_BUILD" = 1 ] || fail 'For a global install with a custom Dockerfile, use scripts/run_test.sh --mode unit.'
    TEMP_BUILD_CONTEXT=$(mktemp -d "${TMPDIR:-/tmp}/odoo-testcontainers-unit.XXXXXX") || fail 'Could not create a temporary Docker build context.'
    trap 'rm -rf "$TEMP_BUILD_CONTEXT"' EXIT
    [ -f "$BUILD_CONTEXT/requirements.txt" ] || fail 'The build context must contain requirements.txt.'
    cp "$BUILD_CONTEXT/requirements.txt" "$TEMP_BUILD_CONTEXT/requirements.txt"
    cp "$DOCKERFILE" "$TEMP_BUILD_CONTEXT/Dockerfile"
    UNIT_CONTEXT=$TEMP_BUILD_CONTEXT/.agents/skills/odoo-testcontainers/unit
    mkdir -p "$UNIT_CONTEXT"
    cp -R "$SKILL_DIR/unit/scripts" "$UNIT_CONTEXT/scripts"
    cp -R "$SKILL_DIR/unit/examples" "$UNIT_CONTEXT/examples"
    DOCKERFILE=$TEMP_BUILD_CONTEXT/Dockerfile
    BUILD_CONTEXT=$TEMP_BUILD_CONTEXT
    CONTAINER_RUNNER=/opt/odoo-testcontainers/unit/scripts/run_tests.py
fi

if [ -z "$HOST_REPO" ]; then HOST_REPO=$REPO_DIR; fi
case "$HOST_REPO" in
    /*) ;;
    *) fail '--host-repo must be an absolute path on the Docker daemon host.' ;;
esac
case "$HOST_REPO" in
    *,*) fail '--host-repo cannot contain a comma when used as a Docker bind mount.' ;;
esac

if [ -z "$EXPECTED_PYTHON" ] && [ "$ODOO_VERSION" = 13 ]; then EXPECTED_PYTHON=3.7.3; fi
if [ -n "${ODOO_UNIT_TEST_IMAGE:-}" ]; then
    IMAGE=$ODOO_UNIT_TEST_IMAGE
elif [ "$ODOO_VERSION" = 13 ]; then
    IMAGE=unittest:odoo13-python373
else
    IMAGE=unittest:odoo$ODOO_VERSION
fi

command -v docker >/dev/null 2>&1 || fail 'Docker is required; host-Python fallback is disabled.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable.'
set --
[ -z "$BASE_IMAGE" ] || set -- --build-arg "ODOO_BASE_IMAGE=$BASE_IMAGE"
docker build --memory 512m --tag "$IMAGE" --file "$DOCKERFILE" --build-arg "ODOO_VERSION=$ODOO_VERSION" "$@" "$BUILD_CONTEXT"

run_image() {
    if [ -n "$CONTAINER_PYTHONPATH" ]; then
        docker run --rm --network none --memory 512m --env "PYTHONPATH=$CONTAINER_PYTHONPATH" --entrypoint python3 "$IMAGE" "$@"
    else
        docker run --rm --network none --memory 512m --entrypoint python3 "$IMAGE" "$@"
    fi
}

run_image -B -c '
import importlib.util, re, sys
version = ".".join(str(part) for part in sys.version_info[:3])
odoo_version, expected, coverage = sys.argv[1:]
print("Python " + version, file=sys.stderr)
if expected and (not re.fullmatch(r"\d+\.\d+\.\d+", expected) or version != expected):
    sys.exit("Wrong test runtime: expected Python " + expected + ", got " + version)
if int(odoo_version) >= 14 and sys.version_info < (3, 8):
    sys.exit("Odoo 14-20 unit images require Python 3.8 or newer")
for module in (["pytest", "coverage"] if coverage else ["pytest"]):
    if importlib.util.find_spec(module) is None:
        sys.exit("Missing test dependency in selected image: " + module)
' "$ODOO_VERSION" "$EXPECTED_PYTHON" "$COVERAGE" || fail 'Unit-test image prerequisites are not satisfied.'

set --
[ -z "$COVERAGE" ] || set -- "$@" --coverage
[ -z "$COVERAGE_MIN" ] || set -- "$@" --coverage-min "$COVERAGE_MIN"
[ -z "$CONTAINER_ADDON" ] || set -- "$@" --addon "$CONTAINER_ADDON"

if [ -n "$CONTAINER_PYTHONPATH" ]; then
    docker run --rm --network none --memory 512m --env "PYTHONPATH=$CONTAINER_PYTHONPATH" \
        --mount "type=bind,source=$HOST_REPO,target=/workspace,readonly" --workdir /workspace \
        --entrypoint python3 "$IMAGE" -B "$CONTAINER_RUNNER" "$@"
else
    docker run --rm --network none --memory 512m \
        --mount "type=bind,source=$HOST_REPO,target=/workspace,readonly" --workdir /workspace \
        --entrypoint python3 "$IMAGE" -B "$CONTAINER_RUNNER" "$@"
fi
