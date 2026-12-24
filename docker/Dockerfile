# Odoo Community 19.0, nightly of 2026-12-15, pinned by digest.
FROM odoo:19.0-20261215@sha256:0b0bac1f55c6d36fbad228601eba490ba7ac819d8e08eb8c25221675ebc10de7 AS base

# Deployable image: official Odoo plus the DockClaim addon, nothing else.
FROM base AS app
COPY --chown=root:root addons /mnt/extra-addons
COPY --chown=root:root demo /opt/dockclaim/demo

# Image of the checks: a pinned headless Chromium, linters and PDF utilities. The source is mounted, not copied, so this
# is rebuilt only when a tool changes.
FROM base AS tooling
USER root
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright PIP_BREAK_SYSTEM_PACKAGES=1 PIP_NO_CACHE_DIR=1
COPY docker/requirements-tools.txt /tmp/requirements-tools.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils ffmpeg \
    && pip3 install --ignore-installed --root-user-action=ignore -r /tmp/requirements-tools.txt \
    && playwright install --with-deps chromium \
    && ln -s "$(find /opt/playwright -type f -name chrome | head -1)" /usr/local/bin/chromium \
    && rm -rf /var/lib/apt/lists/*
COPY docker/requirements-lint.txt /tmp/requirements-lint.txt
RUN pip3 install --root-user-action=ignore -r /tmp/requirements-lint.txt
COPY docker/requirements-a11y.txt /tmp/requirements-a11y.txt
RUN pip3 install --root-user-action=ignore --require-hashes --no-deps -r /tmp/requirements-a11y.txt
USER odoo
