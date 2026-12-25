#!/bin/bash
set -eu
cd "$(dirname "$0")"
python3 -B build_library.py
python3 -B build_library.py --check
