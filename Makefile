VERSION ?= dev

BUILD_DIR = LocationInserter.app/Contents/MacOS
SWIFT_FLAGS = -framework CoreLocation

.PHONY: build install install-linux clean test lint lint-fix release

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

# Linux needs no build step: the Python script runs through uv on demand.
install-linux:
	uv run --quiet --no-project --with-requirements requirements.txt python3 -c "import geopy"

test:
	uv run --with pytest --with geopy --with geographiclib pytest tests/ -v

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
		insert-location-linux.sh \
		requirements.txt \
		README.md \
		LICENSE

clean:
	rm -rf $(BUILD_DIR) LocationInserter.app/Contents/_CodeSignature
	rm -f location-inserter-*.tar.gz
