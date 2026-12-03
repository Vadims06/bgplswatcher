"""BGP-LS session test of a bgplswatcher image: a real peer sends UPDATEs, the forwarded RIB is checked."""
import json
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

NETWORK = "bgpls-protocol-test"
SUBNET = "172.30.250.0/24"
PEER_IP = "172.30.250.1"  # the docker bridge address this script connects from
FORWARDER_IP = "172.30.250.10"
SINK_IP = "172.30.250.11"
AS_NUMBER = 65000

MSG_OPEN, MSG_UPDATE, MSG_NOTIFICATION, MSG_KEEPALIVE = 1, 2, 3, 4
AFI_LS, SAFI_LS = 16388, 71


def message(msg_type: int, body: bytes) -> bytes:
    return b"\xff" * 16 + struct.pack("!HB", 19 + len(body), msg_type) + body


def tlv(tlv_type: int, value: bytes) -> bytes:
    return struct.pack("!HH", tlv_type, len(value)) + value


def node_descriptor(tlv_type: int, isis_id: str) -> bytes:
    return tlv(tlv_type, tlv(512, struct.pack("!I", AS_NUMBER)) + tlv(515, bytes.fromhex(isis_id.replace(".", ""))))


def ls_nlri(nlri_type: int, body: bytes) -> bytes:
    value = b"\x02" + b"\x00" * 8 + body  # IS-IS L2, identifier 0
    return struct.pack("!HH", nlri_type, len(value)) + value


def node(isis_id: str) -> bytes:
    return ls_nlri(1, node_descriptor(256, isis_id))


def link(local: str, remote: str, *link_descriptors: bytes) -> bytes:
    return ls_nlri(2, node_descriptor(256, local) + node_descriptor(257, remote) + b"".join(link_descriptors))


def link_id(local_id: int, remote_id: int) -> bytes:
    return tlv(258, struct.pack("!II", local_id, remote_id))


def prefix_v4(isis_id: str, prefix: str, length: int) -> bytes:
    address = socket.inet_aton(prefix)[: (length + 7) // 8]
    return ls_nlri(3, node_descriptor(256, isis_id) + tlv(265, bytes([length]) + address))


def update_reach(*nlris: bytes) -> bytes:
    reach = struct.pack("!HBB", AFI_LS, SAFI_LS, 4) + socket.inet_aton(PEER_IP) + b"\x00" + b"".join(nlris)
    attributes = (
        b"\x40\x01\x01\x00"  # ORIGIN IGP
        + b"\x40\x02\x00"  # empty AS_PATH, iBGP
        + b"\x40\x05\x04" + struct.pack("!I", 100)
        + b"\x90\x0e" + struct.pack("!H", len(reach)) + reach
    )
    return message(MSG_UPDATE, struct.pack("!H", 0) + struct.pack("!H", len(attributes)) + attributes)


def update_unreach(*nlris: bytes) -> bytes:
    unreach = struct.pack("!HB", AFI_LS, SAFI_LS) + b"".join(nlris)
    attributes = b"\x90\x0f" + struct.pack("!H", len(unreach)) + unreach
    return message(MSG_UPDATE, struct.pack("!H", 0) + struct.pack("!H", len(attributes)) + attributes)


def open_message() -> bytes:
    capabilities = tlv_cap(1, struct.pack("!HBB", AFI_LS, 0, SAFI_LS)) + tlv_cap(65, struct.pack("!I", AS_NUMBER))
    parameters = bytes([2, len(capabilities)]) + capabilities
    return message(MSG_OPEN, struct.pack("!BHH", 4, AS_NUMBER, 90) + socket.inet_aton(PEER_IP) + bytes([len(parameters)]) + parameters)


def tlv_cap(code: int, value: bytes) -> bytes:
    return bytes([code, len(value)]) + value


class Peer:
    """Holds the TCP session and records every message the router under test sends."""

    def __init__(self, open_timeout_sec: float = 30) -> None:
        self.sock = socket.create_connection((FORWARDER_IP, 179), timeout=10)
        self.sock.settimeout(None)  # the reader waits as long as the session lives
        self.received: list[tuple[int, bytes]] = []
        self.sock.sendall(open_message())
        threading.Thread(target=self._read, daemon=True).start()
        wait_for(lambda: self.has(MSG_OPEN), "OPEN from the forwarder", open_timeout_sec)
        self.sock.sendall(message(MSG_KEEPALIVE, b""))
        wait_for(lambda: self.has(MSG_KEEPALIVE), "KEEPALIVE from the forwarder", open_timeout_sec)

    def _read(self) -> None:
        buffer = b""
        while True:
            try:
                chunk = self.sock.recv(65535)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while len(buffer) >= 19:
                length, msg_type = struct.unpack("!HB", buffer[16:19])
                if len(buffer) < length:
                    break
                self.received.append((msg_type, buffer[19:length]))
                buffer = buffer[length:]

    def has(self, msg_type: int) -> bool:
        return any(kind == msg_type for kind, _ in self.received)

    def notifications(self) -> list[tuple[int, int]]:
        return [(body[0], body[1]) for kind, body in self.received if kind == MSG_NOTIFICATION]

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)
        self.sock.sendall(message(MSG_KEEPALIVE, b""))


def reconnect() -> Peer:
    """The forwarder refuses connections while it holds the session in Idle after a reset."""
    for _ in range(10):
        try:
            return Peer(open_timeout_sec=3)
        except (AssertionError, OSError):
            time.sleep(2)
    raise AssertionError("the forwarder did not accept a new session")


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def wait_for(condition, what: str, timeout_sec: float = 30) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {what}")


def session_state() -> int:
    peers = json.loads(run("docker", "exec", "bgpls-forwarder", "gobgp", "neighbor", "-j"))
    return peers[0]["state"]["session_state"]


ESTABLISHED = 6


def forwarded_rib() -> set[str]:
    return set(json.loads(run("docker", "exec", "bgpls-sink", "gobgp", "global", "rib", "-a", "ls", "-j") or "{}"))


def expect_forwarded(expected: set[str], step: str) -> None:
    try:
        wait_for(lambda: forwarded_rib() == expected, step, timeout_sec=15)
    except AssertionError:
        raise AssertionError(f"{step}: forwarded RIB {sorted(forwarded_rib())}, expected {sorted(expected)}")


NODE_1 = "NLRI { NODE { AS:65000 BGP-LS ID:0 0000.0000.0001 ISIS-L2:0 } }"
NODE_2 = "NLRI { NODE { AS:65000 BGP-LS ID:0 0000.0000.0002 ISIS-L2:0 } }"
NODE_3 = "NLRI { NODE { AS:65000 BGP-LS ID:0 0000.0000.0003 ISIS-L2:0 } }"
PREFIX_1 = "NLRI { PREFIXv4 { LOCAL_NODE: 0000.0000.0001 PREFIX: [10.0.0.1/32] } }"
PREFIX_2 = "NLRI { PREFIXv4 { LOCAL_NODE: 0000.0000.0002 PREFIX: [10.0.0.2/32] } }"
LINK_1_2 = "NLRI { LINK { LOCAL_NODE: 0000.0000.0001 REMOTE_NODE: 0000.0000.0002 LINK: 1->2} }"
LINK_2_3 = "NLRI { LINK { LOCAL_NODE: 0000.0000.0002 REMOTE_NODE: 0000.0000.0003 LINK: 3->4} }"


def write_config(directory: Path, name: str, text: str) -> Path:
    path = directory / f"{name}.toml"
    path.write_text(text)
    path.chmod(0o644)
    return path


def start(image: str, directory: Path) -> None:
    sink = write_config(directory, "sink", f"""[global.config]
  as = {AS_NUMBER}
  router-id = "{SINK_IP}"
  topolograph-watcher-endpoint = "127.0.0.1:50052"
""")
    forwarder = write_config(directory, "forwarder", f"""[global.config]
  as = {AS_NUMBER}
  router-id = "{FORWARDER_IP}"
  topolograph-watcher-endpoint = "{SINK_IP}:50051"
  stale_hold_sec = 5

[[neighbors]]
  [neighbors.config]
    neighbor-address = "{PEER_IP}"
    peer-as = {AS_NUMBER}
    passive-mode = true
""")
    run("docker", "network", "create", "--subnet", SUBNET, NETWORK)
    run("docker", "run", "-d", "--name", "bgpls-sink", "--network", NETWORK, "--ip", SINK_IP,
        "-v", f"{sink}:/app/config.toml:ro", image)
    run("docker", "run", "-d", "--name", "bgpls-forwarder", "--network", NETWORK, "--ip", FORWARDER_IP,
        "--sysctl", "net.ipv4.ip_unprivileged_port_start=0", "-v", f"{forwarder}:/app/config.toml:ro", image)
    wait_for(lambda: "BGP peer added successfully" in logs("bgpls-forwarder"), "forwarder start")


def logs(container: str) -> str:
    return subprocess.run(["docker", "logs", container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout


def stop(directory: Path) -> None:
    for container in ("bgpls-forwarder", "bgpls-sink"):
        (directory / f"{container}.log").write_text(logs(container))
    subprocess.run(["docker", "rm", "-f", "bgpls-forwarder", "bgpls-sink"], capture_output=True)
    subprocess.run(["docker", "network", "rm", NETWORK], capture_output=True)


def check_session(expected_version: str) -> None:
    assert f"version={expected_version}" in logs("bgpls-forwarder"), f"forwarder does not report version {expected_version}"
    peer = Peer()
    wait_for(lambda: session_state() == ESTABLISHED, "Established")

    peer.send(update_reach(node("0000.0000.0001"), node("0000.0000.0002"),
                           prefix_v4("0000.0000.0001", "10.0.0.1", 32), prefix_v4("0000.0000.0002", "10.0.0.2", 32),
                           link("0000.0000.0001", "0000.0000.0002", link_id(1, 2))))
    expect_forwarded({NODE_1, NODE_2, PREFIX_1, PREFIX_2, LINK_1_2}, "initial topology")

    # Link NLRI without Link Descriptor TLVs, as a Huawei NetEngine sent it, then a valid NLRI in the same UPDATE.
    peer.send(update_reach(link("0000.0000.0001", "0000.0000.0002"), node("0000.0000.0003")))
    expect_forwarded({NODE_1, NODE_2, NODE_3, PREFIX_1, PREFIX_2, LINK_1_2}, "UPDATE with a Link NLRI without Link Descriptors")
    assert peer.notifications() == [], f"NOTIFICATION after a Link NLRI without Link Descriptors: {peer.notifications()}"
    assert session_state() == ESTABLISHED, "session left Established after a Link NLRI without Link Descriptors"

    peer.send(update_reach(link("0000.0000.0002", "0000.0000.0003", link_id(3, 4))))
    expect_forwarded({NODE_1, NODE_2, NODE_3, PREFIX_1, PREFIX_2, LINK_1_2, LINK_2_3}, "valid Link NLRI")

    peer.send(update_unreach(link("0000.0000.0002", "0000.0000.0003", link_id(3, 4))))
    expect_forwarded({NODE_1, NODE_2, NODE_3, PREFIX_1, PREFIX_2, LINK_1_2}, "withdrawal of a valid link")

    # A declared NLRI length past the attribute end hides the next NLRI boundary: RFC 9552 Section 8.2.2 resets.
    valid = node("0000.0000.0004")
    peer.send(update_reach(valid[:2] + struct.pack("!H", len(valid) - 4 + 8) + valid[4:]))
    wait_for(lambda: peer.notifications(), "NOTIFICATION after an NLRI length error")
    assert peer.notifications()[0][0] == 3, f"expected UPDATE Message Error, got {peer.notifications()}"

    # The session is gone, yet the forwarded RIB keeps the last topology.
    held = {NODE_1, NODE_2, NODE_3, PREFIX_1, PREFIX_2, LINK_1_2}
    wait_for(lambda: session_state() != ESTABLISHED, "session loss")
    time.sleep(3)
    expect_forwarded(held, "RIB while the session is down")

    # The session returns without NODE_3; the fallback timer withdraws it, nothing else changes.
    peer = reconnect()
    wait_for(lambda: session_state() == ESTABLISHED, "Established again")
    peer.send(update_reach(node("0000.0000.0001"), node("0000.0000.0002"),
                           prefix_v4("0000.0000.0001", "10.0.0.1", 32), prefix_v4("0000.0000.0002", "10.0.0.2", 32),
                           link("0000.0000.0001", "0000.0000.0002", link_id(1, 2))))
    expect_forwarded({NODE_1, NODE_2, PREFIX_1, PREFIX_2, LINK_1_2}, "withdrawal of NODE_3 by the timer")

    # A dropped TCP connection, then End-of-RIB without PREFIX_2 withdraws only PREFIX_2.
    # shutdown first: close alone leaves the reader thread's recv() holding the connection
    peer.sock.shutdown(socket.SHUT_RDWR)
    peer.sock.close()
    wait_for(lambda: session_state() != ESTABLISHED, "session loss after TCP drop")
    expect_forwarded({NODE_1, NODE_2, PREFIX_1, PREFIX_2, LINK_1_2}, "RIB after TCP drop")
    peer = reconnect()
    wait_for(lambda: session_state() == ESTABLISHED, "Established after TCP drop")
    peer.send(update_reach(node("0000.0000.0001"), node("0000.0000.0002"),
                           prefix_v4("0000.0000.0001", "10.0.0.1", 32), link("0000.0000.0001", "0000.0000.0002", link_id(1, 2))))
    peer.send(update_unreach())
    expect_forwarded({NODE_1, NODE_2, PREFIX_1, LINK_1_2}, "withdrawal of PREFIX_2 at End-of-RIB")


def main() -> int:
    image, expected_version, report_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    report_dir.mkdir(parents=True, exist_ok=True)
    start(image, report_dir.resolve())
    try:
        check_session(expected_version)
    except AssertionError as error:
        print(f"FAIL: {error}")
        return 1
    finally:
        stop(report_dir)
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
