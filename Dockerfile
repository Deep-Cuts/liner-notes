FROM python:3.13-slim
# The uid the app runs as. Give it the uid that owns your library folder,
# e.g. --build-arg UID=568 on TrueNAS, so filed games and sends work.
ARG UID=1000
# Programs Liner Notes itself never runs, kept for plugins that do (each says so
# on Settings when it is missing). innoextract adds about 9 MB to the image and
# 7zip about 10 MB (20 of its 219 MB; 4.5 MB compressed). Build with
# --build-arg EXTRAS= to leave them out.
ARG EXTRAS="innoextract 7zip"
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-client tini $EXTRAS \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid "$UID" --create-home liner
WORKDIR /app
COPY linernotes ./linernotes
# Liner Notes' shared list of corrections, read at start (corrections.settle_shared).
COPY corrections ./corrections
USER liner
ENV LINER_NOTES_DATA=/data \
    LINER_NOTES_LIBRARY=/library \
    LINER_NOTES_HOST=0.0.0.0 \
    LINER_NOTES_PORT=8460 \
    PYTHONUNBUFFERED=1
EXPOSE 8460
VOLUME ["/data"]
HEALTHCHECK --interval=60s --timeout=5s CMD python3 -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('LINER_NOTES_PORT', '8460'))"
# tini reaps the shared ssh connections once they close; Python as process 1
# would leave them behind as zombies.
ENTRYPOINT ["tini", "--"]
CMD ["python3", "-m", "linernotes"]
