ARG ODOO_BASE_IMAGE=odoo:15.0
FROM ${ODOO_BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/pytest-packages
COPY .agents/skills/odoo-testcontainers/unit/examples/requirements.txt /tmp/unit-test-requirements.txt
COPY .agents/skills/odoo-testcontainers/unit/scripts/ /opt/odoo-testcontainers/unit/scripts/
COPY .agents/skills/odoo-testcontainers/unit/examples/ /opt/odoo-testcontainers/unit/examples/
COPY *requirements.txt /tmp/
USER root
RUN python3 -m pip install --no-cache-dir --target /opt/pytest-packages -r /tmp/unit-test-requirements.txt 'coverage>=7.2,<8' \
    && if [ -f /tmp/test-requirements.txt ] && grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/test-requirements.txt; then \
         (python3 -m pip install --break-system-packages --no-cache-dir -r /tmp/requirements.txt -r /tmp/test-requirements.txt || python3 -m pip install --no-cache-dir -r /tmp/requirements.txt -r /tmp/test-requirements.txt); \
       else \
         (python3 -m pip install --break-system-packages --no-cache-dir -r /tmp/requirements.txt || python3 -m pip install --no-cache-dir -r /tmp/requirements.txt); \
       fi
USER odoo
