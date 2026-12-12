# Liner Notes: plain Python 3.11+, no dependencies.
PY ?= python3

.PHONY: run test hero check

run:
	$(PY) -m linernotes

test:
	$(PY) -m unittest discover -s tests

hero:
	$(PY) docs/assets/hero.py

# What CI and the pre-push check run.
check: test
	$(PY) -m compileall -q linernotes
	node --check linernotes/web/static/app.js
	$(PY) scripts/check_js.py linernotes/web/static/app.js
