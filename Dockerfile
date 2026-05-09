FROM python:3.12-slim

# Playwright requires these system libraries — NIXPACKS cannot handle them
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 \
    libatk-bridge2.0-0 \
    libdrm2 \
    libxkbcommon0 \
    libgbm1 \
    libgtk-3-0 \
    libasound2 \
    libxrandr2 \
    libxss1 \
    libx11-xcb1 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install uv
RUN pip install --no-cache-dir uv

WORKDIR /app

# Copy dependency files first (cache layer)
COPY pyproject.toml uv.lock ./

# Install dependencies
RUN uv sync --frozen --no-dev

# Install Playwright Chromium and its deps
RUN uv run playwright install chromium --with-deps

# Copy application code
COPY . .

# Gap #12 — persistent volume marker
# Railway: mount a volume at /app/vault via the dashboard (Mount Path: /app/vault)
# This ensures members.md and run history survive redeploys.
# For local docker run: docker run -v vault-data:/app/vault ...
VOLUME /app/vault

# Ensure vault subdirectories exist (created at runtime if volume is fresh)
RUN mkdir -p vault/data vault/runs vault/secrets vault/skills vault/projects

EXPOSE 8080

CMD ["uv", "run", "uvicorn", "skool_manager.main:app", "--host", "0.0.0.0", "--port", "8080"]
