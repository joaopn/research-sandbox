#!/bin/sh
# research — RS's control code in the rs-broker image: the container's own process
# (no arguments given to `docker run`) and every `docker exec … research …`.
#
# Called as root, as both are, it drops to the operator's ids for good before any
# of RS's Python runs: RS_UID and RS_GID, with the group of Docker's socket.
set -eu

fail() {
    echo "error: $*" >&2
    exit 1
}

# The folder RS keeps its data in: there, and the operator's. One that Docker has
# just made for the mount is root's and empty, and is handed over.
check_data_folder() {
    case ${RS_DATA:-} in
        "") fail "RS_DATA is not set. Set it to the folder RS keeps its data in, as an absolute path." ;;
        /*) ;;
        *) fail "RS_DATA must be an absolute path, and it is $RS_DATA." ;;
    esac
    [ -d "$RS_DATA" ] || fail "the data folder $RS_DATA (RS_DATA) is not in RS's container. Mount it there under the same path."
    owner=$(stat -c %u "$RS_DATA")
    if [ "$owner" = 0 ] && [ -z "$(ls -A "$RS_DATA")" ]; then
        chown "$uid:$gid" "$RS_DATA"
    elif [ "$owner" = 0 ]; then
        fail "the data folder $RS_DATA belongs to root, but RS runs as user $uid (RS_UID). Give the folder to user $uid."
    elif [ "$owner" != "$uid" ]; then
        fail "the data folder $RS_DATA belongs to user $owner, but RS runs as user $uid (RS_UID). Give the folder to user $uid, or set RS_UID and RS_GID to its owner's."
    fi
}

if [ "$(id -u)" = 0 ]; then
    uid=${RS_UID:-1000} gid=${RS_GID:-1000}
    for id in "$uid" "$gid"; do
        case $id in
            0* | *[!0-9]*) fail "RS_UID and RS_GID must be the ids of an ordinary user and group, and they are $uid and $gid." ;;
        esac
    done
    if [ "$*" = "broker __run-container" ]; then
        check_data_folder
        # How an earlier start went, left by a container that was killed.
        rm -f "${RS_CACHE:-$RS_DATA/cache}/run/start-state"
    fi
    socket=/var/run/docker.sock
    if [ -S "$socket" ]; then
        groups=--groups=$(stat -L -c %g "$socket")
    else
        groups=--clear-groups
    fi
    exec setpriv --reuid="$uid" --regid="$gid" "$groups" --no-new-privs "$0" "$@"
fi
exec python3 /opt/research-sandbox/cli/main.py "$@"
