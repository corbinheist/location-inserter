#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Update Email Signature
# @raycast.mode compact

# Optional parameters:
# @raycast.icon ✉️
# @raycast.packageName Location Inserter

# Documentation:
# @raycast.description Push current location into Gmail signatures for every configured account
# @raycast.author Corbin

/Users/corbin/git/location-inserter/.venv/bin/python3 /Users/corbin/git/location-inserter/update_signature.py
