VERSION ?= dev

BUILD_DIR = LocationInserter.app/Contents/MacOS
SWIFT_FLAGS = -framework CoreLocation
FLIGHT_SWIFT_FLAGS = -framework EventKit

.PHONY: build install clean test lint lint-fix release release-check render-writer install-writer uninstall-writer

REPO_DIR := $(shell pwd)
WRITER_LABEL = com.corbinheist.location-writer
WRITER_PLIST = $(HOME)/Library/LaunchAgents/$(WRITER_LABEL).plist
# The writer writes and commits. Install with WRITE=0 for a dry run.
WRITE ?= 1
MODE_ARG = $(if $(filter 1,$(WRITE)),,<string>--dry-run</string>)
WRITER_OUT ?= $(WRITER_PLIST)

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
	swiftc get_active_flight.swift -o $(BUILD_DIR)/get_active_flight_arm64 \
		-target arm64-apple-macosx14.0 $(FLIGHT_SWIFT_FLAGS)
	swiftc get_active_flight.swift -o $(BUILD_DIR)/get_active_flight_x86_64 \
		-target x86_64-apple-macosx14.0 $(FLIGHT_SWIFT_FLAGS)
	lipo -create \
		$(BUILD_DIR)/get_active_flight_arm64 \
		$(BUILD_DIR)/get_active_flight_x86_64 \
		-output $(BUILD_DIR)/get_active_flight
	rm $(BUILD_DIR)/get_active_flight_arm64 $(BUILD_DIR)/get_active_flight_x86_64
	codesign -s - --force $(BUILD_DIR)/get_active_flight
	codesign -s - --force LocationInserter.app

install: build
	uv venv
	uv pip install -r requirements.txt

test:
	uv run --with pytest --with geopy --with geographiclib --with pycountry pytest tests/ -v

lint:
	uv run --with ruff ruff check .
	uv run --with ruff ruff format --check .
	swiftformat --lint get_location.swift get_active_flight.swift

lint-fix:
	uv run --with ruff ruff check --fix .
	uv run --with ruff ruff format .
	swiftformat get_location.swift get_active_flight.swift

release: clean build
	tar czf location-inserter-$(VERSION).tar.gz \
		LocationInserter.app \
		insert_location.py \
		insert_coordinates.py \
		location.py \
		insert-location.sh \
		insert-coordinates.sh \
		requirements.txt \
		identity.toml.example \
		README.md \
		LICENSE

# Unpack the archive in a separate directory and import the entry point there,
# so that a module missing from the archive fails the check.
release-check:
	rm -rf build/release-check
	mkdir -p build/release-check
	tar xzf location-inserter-$(VERSION).tar.gz -C build/release-check
	cd build/release-check && python3 -I -c "import sys; sys.path.insert(0, '.'); import insert_location, insert_coordinates"
	@echo "release archive imports cleanly"

clean:
	rm -rf $(BUILD_DIR) LocationInserter.app/Contents/_CodeSignature build/release-check
	rm -f location-inserter-*.tar.gz

render-writer:
	mkdir -p $(dir $(WRITER_OUT))
	sed -e 's|@REPO_DIR@|$(REPO_DIR)|g' -e 's|@HOME@|$(HOME)|g' \
		-e 's|@MODE_ARG@|$(MODE_ARG)|' \
		$(WRITER_LABEL).plist.template > $(WRITER_OUT)
	plutil -lint $(WRITER_OUT)

install-writer: render-writer
	-launchctl bootout gui/$(shell id -u) $(WRITER_PLIST) 2>/dev/null
	launchctl bootstrap gui/$(shell id -u) $(WRITER_PLIST)
	@echo "Writer installed (WRITE=$(WRITE)). Log: ~/Library/Logs/location-writer.log"

uninstall-writer:
	-launchctl bootout gui/$(shell id -u) $(WRITER_PLIST)
	rm -f $(WRITER_PLIST)
