#!/bin/sh
# Test the bundled suite from the checkout root. Requires Docker and a locally reviewed image.
set -eu
test -d tests
test -d plugins/yap-to-product
exec docker run --rm --pull=never --network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges --user=65534:65534 --pids-limit=96 --memory=512m --cpus=1 --tmpfs /tmp:rw,nosuid,nodev,size=64m -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 --mount "type=bind,src=$PWD/plugins,dst=/src/plugins,readonly" --mount "type=bind,src=$PWD/runtime,dst=/src/runtime,readonly" --mount "type=bind,src=$PWD/tests,dst=/src/tests,readonly" --mount "type=bind,src=$PWD/example.json,dst=/src/example.json,readonly" -w /src "${1:-yap-tests:local}" python3 -B -m unittest discover -s tests -v
