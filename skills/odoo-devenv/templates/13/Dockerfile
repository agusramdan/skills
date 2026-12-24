FROM odoo:13.0

USER root

COPY requirements.txt /tmp/requirements.txt
RUN if grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/requirements.txt; then \
      pip3 install --no-cache-dir -r /tmp/requirements.txt; \
    fi

USER odoo
