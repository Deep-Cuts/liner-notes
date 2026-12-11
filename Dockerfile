FROM python:3.13-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --create-home liner
WORKDIR /app
COPY linernotes ./linernotes
USER liner
ENV LINER_NOTES_DATA=/data \
    LINER_NOTES_LIBRARY=/library \
    LINER_NOTES_HOST=0.0.0.0 \
    LINER_NOTES_PORT=8460 \
    PYTHONUNBUFFERED=1
EXPOSE 8460
VOLUME ["/data"]
HEALTHCHECK --interval=60s --timeout=5s CMD python3 -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('LINER_NOTES_PORT', '8460'))"
CMD ["python3", "-m", "linernotes"]
