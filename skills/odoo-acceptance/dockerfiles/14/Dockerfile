ARG ODOO_BASE_IMAGE=odoo:14.0
FROM ${ODOO_BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY *requirements.txt /tmp/
USER root
RUN (python3 -m pip install --break-system-packages --no-cache-dir -r /tmp/requirements.txt || python3 -m pip install --no-cache-dir -r /tmp/requirements.txt) \
    && if [ -f /tmp/test-requirements.txt ] && grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/test-requirements.txt; then \
         (python3 -m pip install --break-system-packages --no-cache-dir -r /tmp/test-requirements.txt || python3 -m pip install --no-cache-dir -r /tmp/test-requirements.txt); \
       fi
USER odoo
