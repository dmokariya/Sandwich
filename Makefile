PYTHON ?= python3

.PHONY: all verify test schema docs pin run backup smoke logs watchdog watchdog-install

logs:
	$(PYTHON) tools/logs.py

all: verify test

schema:
	$(PYTHON) tools/ci/sync_schema.py

docs:
	$(PYTHON) tools/ci/sync_docs.py

pin:
	$(PYTHON) tools/ci/pin_manifest.py

verify:
	$(PYTHON) tools/ci/sync_schema.py --check
	$(PYTHON) tools/ci/sync_docs.py --check
	$(PYTHON) tools/ci/verify.py

test:
	$(PYTHON) -m unittest discover -s tests -v

run:
	$(PYTHON) -m app.main

backup:
	$(PYTHON) tools/backup.py

watchdog:
	bash scripts/watchdog.sh

watchdog-install:
	mkdir -p "$$HOME/Library/LaunchAgents"
	cp scripts/com.sandwich.watchdog.plist "$$HOME/Library/LaunchAgents/com.sandwich.watchdog.plist"
	-launchctl bootout gui/$$(id -u)/com.sandwich.watchdog 2>/dev/null
	launchctl bootstrap gui/$$(id -u) "$$HOME/Library/LaunchAgents/com.sandwich.watchdog.plist"

smoke:
	$(PYTHON) -m unittest tests.smoke.test_live_server_smoke tests.smoke.test_port_6262_smoke -v
