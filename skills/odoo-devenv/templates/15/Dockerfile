FROM odoo:15.0

USER root

COPY *requirements.txt /tmp/
COPY .runtime/oca-dependencies/requirements.txt /tmp/oca-repository-requirements.txt
RUN set -eu; \
    requirements="-r /tmp/requirements.txt -r /tmp/oca-repository-requirements.txt"; \
    has_requirements=false; \
    if grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/requirements.txt /tmp/oca-repository-requirements.txt; then has_requirements=true; fi; \
    if [ -f /tmp/test-requirements.txt ]; then \
      requirements="$requirements -r /tmp/test-requirements.txt"; \
      if grep -Eq '^[[:space:]]*[^#[:space:]]' /tmp/test-requirements.txt; then has_requirements=true; fi; \
    fi; \
    if [ "$has_requirements" = true ]; then \
      (pip3 install --break-system-packages --no-cache-dir $requirements || pip3 install --no-cache-dir $requirements); \
    fi

USER odoo
