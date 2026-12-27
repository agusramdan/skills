ARG ODOO_BASE_IMAGE=odoo:13.0@sha256:487514270bff6f4a37cfb7532a2f513cfca7ea4ce996f628c6d9edd4502be2a6
FROM ${ODOO_BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/opt/pytest-packages

WORKDIR /workspace
COPY .agents/skills/odoo-testcontainers/unit/examples/requirements.txt /tmp/unit-test-requirements.txt
COPY .agents/skills/odoo-testcontainers/unit/scripts/ /opt/odoo-testcontainers/unit/scripts/
COPY .agents/skills/odoo-testcontainers/unit/examples/ /opt/odoo-testcontainers/unit/examples/
COPY *requirements.txt /tmp/

USER root
RUN python3 -m pip install --no-cache-dir --upgrade pip==23.3.2 \
    && python3 -m pip install --no-cache-dir --target /opt/pytest-packages -r /tmp/unit-test-requirements.txt \
    && if [ -f /tmp/test-requirements.txt ] && grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/test-requirements.txt; then \
         python3 -m pip install --no-cache-dir -r /tmp/requirements.txt -r /tmp/test-requirements.txt; \
       else \
         python3 -m pip install --no-cache-dir -r /tmp/requirements.txt; \
       fi \
    && python3 -m pip install --no-cache-dir coverage==7.2.7 \
    && python3 -c "import sys, pytest, jwt, cryptography, coverage; assert sys.version_info[:3] == (3, 7, 3), sys.version"
USER odoo
