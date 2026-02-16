build:
	mkdir -p LocationInserter.app/Contents/MacOS
	swiftc get_location.swift -o LocationInserter.app/Contents/MacOS/get_location -framework CoreLocation
	codesign -s - --force LocationInserter.app

install: build
	uv venv
	uv pip install -r requirements.txt

clean:
	rm -rf LocationInserter.app/Contents/MacOS LocationInserter.app/Contents/_CodeSignature

.PHONY: build install clean
