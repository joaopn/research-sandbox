#!/usr/bin/env python3
"""rs-loopback-fwd — bridge a box's loopback service onto its bridge interface.

Part of F3 (surfacing a 127.0.0.1-bound in-box service as a webui tab). A great
many dev servers, notebook servers, and multi-process apps bind 127.0.0.1 by
default, which is unreachable from outside the container's netns — that
invisibility IS the container boundary. This tool, staged + launched by the host
reconcile (rscore._reconcile_loopback_bridges) ONLY for an operator-registered
exported port, republishes the loopback service (127.0.0.1:<port>, else
[::1]:<port>) onto the box's own bridge IP at the SAME port, so the webui reaches it at rs-project-<name>:<port> exactly as it
reaches a 0.0.0.0-bound service. It never touches the host netns and runs entirely
inside the box.

ON DEMAND (B146): the forwarder holds <bridge IP>:<port> ONLY while an app listens
on 127.0.0.1:<port> or [::1]:<port> and nothing but the forwarder listens on any
other address at that port; otherwise it closes its listener (connections already
being relayed carry on). It re-reads the container's socket table every
LISTEN_CHECK_INTERVAL_S. Holding the address while no loopback app needs it broke
a later wildcard bind of the same port — a `docker run -p <port>:…` inside the
project failed "address already in use": on Linux a LISTENING socket bound to a
specific address blocks a later 0.0.0.0/:: bind of its port (and a listening
wildcard socket blocks a later specific bind) whatever either side sets for
SO_REUSEADDR (only SO_REUSEPORT on both would share it, and Docker does not set
it). The listener sets SO_REUSEADDR for another reason: it lets a bind ignore the
TIME_WAIT sockets the forwarder's closed relayed connections leave on its address
for about 60 s, which otherwise block both Docker's publish and the forwarder's
own re-bind after an app restart.

Binding the box's SPECIFIC bridge IP (not 0.0.0.0) is load-bearing: 0.0.0.0:<port>
overlaps 127.0.0.1:<port> and would EADDRINUSE against the app, but a distinct
specific address coexists with the loopback listener. A genuinely 0.0.0.0-bound app
already holds the bridge IP (and is already reachable), so the forwarder does not
bind beside it — the accepted loopback-only contract (F3 Fork C).

GROUPS (STAGE_PASSTHROUGH_PORTS): one process may serve SEVERAL ports (a
pass-through span) — each argv port is checked and bound on its own, and every
argv port gets its own pidfile holding this pid, written at start whether its
address is bound or not (the host reconcile's liveness check reads one per port
and relaunches when it is missing). A port that fails to bind is skipped until
the next check (never aborts its siblings); the process keeps running while no
port is bound. The single-port invocation (rs_sandbox's box expose, the
sandbox-box image bake) is the count==1 case of the same contract.
"""
import asyncio
import os
import socket
import sys
from pathlib import Path

# Read granularity for the relay pumps — NOT a cap (the OS enforces its own socket
# buffer bounds); just how much each read() hands back so a large transfer streams
# rather than buffering whole. 64 KiB is a common pipe / TCP-window chunk.
_CHUNK = 65536
_PIDFILE_DIR = Path("/tmp/rs-loopback-fwd")
# The loopback addresses a registered port's app may listen on, dialled in this
# order per client connection. 127.0.0.1 first: the F3 contract is that a
# registered port is assumed 127.0.0.1-bound, so that stays the primary case (and
# decides which app wins if two different apps hold 127.0.0.1:<port> and
# [::1]:<port>). ::1 second: in RS containers `localhost` resolves to ::1 before
# 127.0.0.1, so a dev server started on its `localhost` default listens there and
# was unreachable before this fallback. On a container with IPv6 off on lo the ::1
# dial raises OSError like a refusal and is skipped.
_LOOPBACK_HOSTS = ("127.0.0.1", "::1")
# How often the socket table is re-read to decide, per port, whether to hold or
# release the bridge address (seconds). It is how long a tab waits after its app
# starts, and the window in which a switch from an app inside the container to a
# Docker publish on the same port could still collide. Half of it doubles a cheap
# read; ten times it makes a freshly started app's tab fail for ten seconds.
LISTEN_CHECK_INTERVAL_S = 1
# The container's socket tables, IPv4 then IPv6; a row's `st` of 0A is LISTEN
# (include/net/tcp_states.h, TCP_LISTEN = 10).
_PROC_NET_TCP = ("/proc/net/tcp", "/proc/net/tcp6")
_TCP_LISTEN = "0A"


def _bridge_ip() -> str:
    """The box's primary non-loopback IP — the address rs-project-<name> resolves
    to on rs-net-<project>. docker seeds /etc/hosts (container-name -> eth0 IP), so
    gethostbyname(gethostname()) returns it on a single-homed box."""
    return socket.gethostbyname(socket.gethostname())


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(_CHUNK)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def _handle(client_reader: asyncio.StreamReader,
                  client_writer: asyncio.StreamWriter, port: int) -> None:
    for host in _LOOPBACK_HOSTS:
        try:
            backend_reader, backend_writer = await asyncio.open_connection(
                host, port)
            break
        except OSError:
            # Refused (nothing on this address) or the address is unavailable —
            # try the next loopback address.
            continue
    else:
        # No loopback address answered: app not up yet or gone — drop this
        # client, keep serving; it resolves once the app starts listening.
        client_writer.close()
        return
    await asyncio.gather(
        _pump(client_reader, backend_writer),
        _pump(backend_reader, client_writer),
    )


def _proc_addr(hex_addr: str) -> str:
    """A /proc/net/tcp{,6} address field's IP as text. The kernel prints each
    32-bit word of the address in host byte order, so every 4-byte group is
    reversed on a little-endian machine before it reads as network order."""
    raw = bytes.fromhex(hex_addr)
    if sys.byteorder == "little":
        raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    return socket.inet_ntop(socket.AF_INET if len(raw) == 4 else socket.AF_INET6,
                            raw)


def _listeners(ports: set[int]) -> dict[int, list[tuple[str, int]]]:
    """Every LISTEN row at one of `ports` in the container's socket tables, as
    port -> [(address, socket inode)]. A table that cannot be read (IPv6 off)
    contributes nothing."""
    found: dict[int, list[tuple[str, int]]] = {}
    for path in _PROC_NET_TCP:
        try:
            lines = Path(path).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            if len(f) < 10 or f[3] != _TCP_LISTEN:
                continue
            addr_hex, _, port_hex = f[1].partition(":")
            port = int(port_hex, 16)
            if port in ports:
                found.setdefault(port, []).append((_proc_addr(addr_hex), int(f[9])))
    return found


def _socket_inodes(server: asyncio.base_events.Server) -> set[int]:
    return {os.fstat(s.fileno()).st_ino for s in server.sockets}


async def _main(ports: list[int]) -> int:
    ip = _bridge_ip()
    # Every argv port gets its pidfile at start, bound or not: the host
    # reconcile keys liveness + teardown per port (a group's files all hold the
    # same pid) and relaunches a port whose file is missing.
    _PIDFILE_DIR.mkdir(parents=True, exist_ok=True)
    for port in ports:
        (_PIDFILE_DIR / f"{port}.pid").write_text(f"{os.getpid()}\n")

    def _make_cb(p: int):
        async def _cb(reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
            await _handle(reader, writer, p)
        return _cb

    servers: dict[int, asyncio.base_events.Server] = {}
    wanted = set(ports)
    while True:
        rows = _listeners(wanted)
        for port in ports:
            server = servers.get(port)
            own = _socket_inodes(server) if server else set()
            here = [(a, ino) for a, ino in rows.get(port, []) if ino not in own]
            loopback_app = any(a in _LOOPBACK_HOSTS for a, _ in here)
            other = any(a not in _LOOPBACK_HOSTS for a, _ in here)
            if loopback_app and not other:
                if server is not None:
                    continue
                try:
                    # reuse_address=True is load-bearing. SO_REUSEADDR does NOT
                    # let us coexist with a wildcard app: on Linux a LISTENING
                    # socket on the port blocks a later bind of the specific
                    # address, and a LISTENING specific-address socket blocks a
                    # later 0.0.0.0/:: bind, whatever either side sets — so our
                    # bind still fails against an app that took the port since
                    # the check (below), and we hold the address only while a
                    # loopback app needs it. What the flag does is let a bind
                    # ignore TIME_WAIT sockets: a relayed connection the
                    # forwarder closes first leaves one on <bridge IP>:<port> for
                    # about 60 s, and it inherits the listener's flag. Without
                    # it, that TIME_WAIT refused both Docker's publish of the
                    # port (Docker sets SO_REUSEADDR) and our own re-bind after
                    # an app restart, for its whole lifetime (measured
                    # 2026-12-20). The happy path (eth0:<port> vs
                    # 127.0.0.1:<port>, two distinct specific addresses)
                    # coexists either way.
                    servers[port] = await asyncio.start_server(
                        _make_cb(port), host=ip, port=port, reuse_address=True)
                except OSError as e:
                    # Bind failed — an app took the address meanwhile. Skip THIS
                    # port until the next check (a group must never abort its
                    # siblings).
                    print(f"rs-loopback-fwd: bind {ip}:{port} failed ({e}); "
                          f"skipping until the next check", file=sys.stderr)
            elif server is not None:
                # No loopback app, or something else listens at this port:
                # release the address. close() stops listening only; connections
                # already being relayed carry on.
                server.close()
                del servers[port]
        await asyncio.sleep(LISTEN_CHECK_INTERVAL_S)


def main() -> int:
    args = sys.argv[1:]
    if not args or not all(a.isdigit() for a in args):
        print("usage: rs-loopback-fwd <port> [<port> ...]", file=sys.stderr)
        return 2
    try:
        return asyncio.run(_main([int(a) for a in args]))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
