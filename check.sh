#!/bin/sh
# Fast checks, no live capture, downloads or installed speech models.
set -eu
cd "$(dirname "$0")"
python3 -m unittest discover -s tests -v
python3 -m compileall -q ./*.py tests
for file in web/*.js web/tab-helper/*.js; do node --check "$file"; done
for file in ./*.sh; do sh -n "$file"; done
if [ "$(uname -s)" = Darwin ]; then
    if xcrun --sdk macosx --show-sdk-version | awk -F. '{exit !($1 > 15 || ($1 == 15 && $2 >= 2))}'; then
        swiftc -typecheck macos/Capture.swift
    fi
    swiftc -typecheck macos/Guide.swift macos/main.swift
    swiftc -typecheck macos/Guide.swift tests/macos/main.swift
    swiftc -typecheck macos/shortcut-key.swift
fi
