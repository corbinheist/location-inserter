VERSION ?= dev

BUILD_DIR = LocationInserter.app/Contents/MacOS
SWIFT_FLAGS = -framework CoreLocation

REPO_DIR := $(shell pwd)
AGENT_LABEL = com.corbinheist.location-inserter
AGENT_PLIST = $(HOME)/Library/LaunchAgents/$(AGENT_LABEL).plist

.PHONY: build install clean test lint lint-fix release install-agent uninstall-agent agent-log

build:
	mkdir -p $(BUILD_DIR)
	swiftc get_location.swift -o $(BUILD_DIR)/get_location_arm64 \
		-target arm64-apple-macosx13.0 $(SWIFT_FLAGS)
	swiftc get_location.swift -o $(BUILD_DIR)/get_location_x86_64 \
		-target x86_64-apple-macosx13.0 $(SWIFT_FLAGS)
	lipo -create \
		$(BUILD_DIR)/get_location_arm64 \
		$(BUILD_DIR)/get_location_x86_64 \
		-output $(BUILD_DIR)/get_location
	rm $(BUILD_DIR)/get_location_arm64 $(BUILD_DIR)/get_location_x86_64
	codesign -s - --force LocationInserter.app

install: build
	uv venv
	uv pip install -r requirements.txt

test:
	uv run --with pytest --with geopy --with geographiclib \
		--with google-api-python-client --with google-auth-oauthlib --with keyring \
		pytest tests/ -v

lint:
	uv run --with ruff ruff check .
	uv run --with ruff ruff format --check .
	swiftformat --lint get_location.swift

lint-fix:
	uv run --with ruff ruff check --fix .
	uv run --with ruff ruff format .
	swiftformat get_location.swift

release: clean build
	tar czf location-inserter-$(VERSION).tar.gz \
		LocationInserter.app \
		insert_location.py \
		insert-location.sh \
		requirements.txt \
		README.md \
		LICENSE

clean:
	rm -rf $(BUILD_DIR) LocationInserter.app/Contents/_CodeSignature
	rm -f location-inserter-*.tar.gz

install-agent:
	mkdir -p $(HOME)/Library/LaunchAgents
	sed -e 's|@REPO_DIR@|$(REPO_DIR)|g' -e 's|@HOME@|$(HOME)|g' \
		$(AGENT_LABEL).plist.template > $(AGENT_PLIST)
	-launchctl bootout gui/$(shell id -u) $(AGENT_PLIST) 2>/dev/null
	launchctl bootstrap gui/$(shell id -u) $(AGENT_PLIST)
	@echo "Agent installed. Tail logs with: make agent-log"

uninstall-agent:
	-launchctl bootout gui/$(shell id -u) $(AGENT_PLIST)
	rm -f $(AGENT_PLIST)

agent-log:
	tail -f $(HOME)/Library/Logs/location-inserter.log
