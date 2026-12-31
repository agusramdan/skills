FROM mcr.microsoft.com/playwright:v1.66.0-noble

WORKDIR /workspace
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN mkdir -p test-results/artifacts && chown -R pwuser:pwuser /workspace
USER pwuser
