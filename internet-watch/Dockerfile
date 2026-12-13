FROM python:3.14.11-slim-trixie@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e AS base
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Target: test (docker build --target test .)
FROM base AS test
RUN pip install --no-cache-dir ".[dev]"
COPY tests ./tests
COPY config.example.toml internet-watch ./
RUN python -m pytest -q tests

# Target: production. Pings go out on an ICMP datagram socket, which Docker
# allows every user in the container, so nothing here needs root.
FROM base AS production
RUN useradd --uid 1000 --create-home app
USER app
CMD ["internet-watch", "run", "/config/config.toml"]
