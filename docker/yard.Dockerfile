# The environment `make check` runs in on a Switchyard place (.yard.toml): Python
# 3.11, the oldest Liner Notes supports (the pre-push hook runs it as python3.11),
# node for the page script checks, and git and ssh for the tests that use them. No
# Liner Notes code is in it; the run mounts the synced tree at /src. The app's own
# image is the Dockerfile at the root.

FROM node:22-trixie-slim AS node

FROM python:3.11-slim
# media-types gives /etc/mime.types, which the page server's content types come
# from on the desk and in CI; without it Python 3.11 guesses older ones.
# eatmydata: the tests sync many small files and databases in temporary
# folders, and on the place's disk those syncs made the suite take 1.7x as long
# as on the desk. /dev/shm is faster still but noexec, and the tests run
# programs they write there. The entry script runs every job under it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends make git openssh-client media-types eatmydata \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
# Jobs run as the place user's uid, which has no passwd entry here, and
# ssh-keygen refuses to run without one: the entry script adds it.
RUN chmod 666 /etc/passwd
COPY --chmod=755 docker/yard-entry.sh /usr/local/bin/yard-entry
ENTRYPOINT ["yard-entry"]
ENV PYTHONDONTWRITEBYTECODE=1
