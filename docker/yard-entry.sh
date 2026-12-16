#!/bin/sh
# Runs before every job on a Switchyard place. The job's uid is the place
# user's, unknown to this image; ssh-keygen (tests/test_devices.py and others)
# fails without a passwd entry, so give it one.
set -e
if ! whoami > /dev/null 2>&1; then
  echo "yard:x:$(id -u):$(id -g):yard:${HOME:-/tmp}:/bin/sh" >> /etc/passwd
fi
# A job's files are thrown away when it ends, so syncing them to disk is wasted
# time (see the Dockerfile).
exec eatmydata "$@"
