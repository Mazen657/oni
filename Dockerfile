FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY oni ./oni
COPY desktop_agent ./desktop_agent
RUN pip install --no-cache-dir . && useradd -m oni && mkdir -p /data && chown oni /data
USER oni
ENV ONI_DB=/data/oni.db ONI_ARTIFACTS=/data/artifacts ONI_HOST=0.0.0.0 ONI_WORKSPACE=/data/workspace
VOLUME /data
HEALTHCHECK CMD python -c "import httpx,os;httpx.get('http://127.0.0.1:8000/docs',timeout=3).raise_for_status()"
CMD ["python", "-m", "oni.app"]
