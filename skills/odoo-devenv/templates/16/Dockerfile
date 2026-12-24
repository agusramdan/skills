FROM odoo:16.0

USER root

# Keep the crypto stack compatible with Odoo 16's urllib3 1.26.5.
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir -r /tmp/requirements.txt

USER odoo
