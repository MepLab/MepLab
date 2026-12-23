FROM python:3.13-slim
LABEL io.hass.type="app" io.hass.version="0.12.0" io.hass.arch="amd64|aarch64"
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps .
WORKDIR /data
CMD ["tm7-web"]
