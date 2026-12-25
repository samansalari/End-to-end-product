#!/bin/sh
# Called via /bin/sh from the installed plug-in. No local checkout or cwd lookup.
set -eu
umask 077
root=$(CDPATH='' cd -P -- "$(/usr/bin/dirname "$0")" && pwd)
case "$(/usr/bin/uname -s)" in
    Darwin)
        PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
        export PATH
        # GUI sessions don't necessarily inherit a terminal's PATH.
        candidates="/opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3"
        ;;
    *) candidates="python3" ;;
esac
for python in $candidates; do
    if "$python" -IB -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
        exec "$python" -IB "$root/connect.py" "$@"
    fi
done
echo "Yap needs Python 3.11 or newer. On macOS use the signed python.org installer, then retry setup." >&2
exit 1
