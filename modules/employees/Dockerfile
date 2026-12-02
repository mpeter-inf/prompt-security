# Build context: repository root
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/srv/shared
RUN useradd --system --uid 10006 --home /srv app && mkdir -p /data && chown app /data
WORKDIR /srv
# Optional corporate/proxy CA (TLS inspection) – certificate verification stays enabled
COPY certs/extra-ca/ /usr/local/share/ca-certificates/extra/
RUN find /usr/local/share/ca-certificates/extra -type f ! -name '*.crt' -delete && update-ca-certificates >/dev/null
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt
COPY requirements /tmp/requirements
RUN pip install --no-cache-dir -r /tmp/requirements/app.txt
COPY shared /srv/shared
COPY modules/employees/app /srv/app
COPY modules/employees/documents /srv/documents
COPY modules/employees/cards.json /srv/cards.json
COPY shared/static/lab.css /srv/app/static/lab.css
COPY shared/static/lab-nav.js /srv/app/static/lab-nav.js
COPY scripts/docker-ca-entrypoint.sh /usr/local/bin/ca-entrypoint.sh
USER app
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
ENTRYPOINT ["/usr/local/bin/ca-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
