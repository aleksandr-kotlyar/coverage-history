#!/bin/sh
set -eu

python3 -m pip install -q coverage==7.13.4
python3 -m coverage run --include=demo/checkout.py,demo/rates.py -m unittest discover -s demo
mkdir -p build
python3 -m coverage lcov -o build/current.info
genhtml build/current.info --title Checkout -o build/html
