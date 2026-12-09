# JIT bailout entry-value recovery analyzer.
#
# The image contains the Python standard-library web app AND Coq (Debian
# package), so the page can compile and axiom-check every generated
# certificate at runtime.  The generated .v files also work with any
# standalone Coq installation.

FROM python:3.11-slim-bookworm

# Coq 8.16.1 from Debian bookworm (provides /usr/bin/coqc and the core
# standard library used by the self-contained certificates).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        coq \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && coqc --version

WORKDIR /app

# Application code (pure Python standard library; no pip dependencies).
COPY app/ /app/app/

ENV HOST=0.0.0.0 \
    PORT=8080 \
    COQC=coqc \
    PYTHONUNBUFFERED=1

EXPOSE 8080

# Lightweight health check against the stdlib server.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).status==200 else 1)"

CMD ["python3", "/app/app/server.py"]
