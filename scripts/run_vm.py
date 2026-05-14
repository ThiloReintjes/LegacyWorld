#!/usr/bin/env python3
"""Simple script to start and run the VM indefinitely until interrupted."""

import logging
import signal
import sys
import time
from pathlib import Path

# Add src to path to import bench_core modules
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_core.vm import VM

# VM configuration paths
QEMU_IMG_PATH = "/opt/homebrew/bin/qemu-img"
QEMU_SYSTEM_PATH = "/opt/homebrew/bin/qemu-system-aarch64"
BASE_IMAGE_PATH = "snapshots/win-base.qcow2"

DEFAULT_BENCH_SVC_PORT = 5000
DEFAULT_RDP_HOST_PORT = 3389


def pick_host_port(preferred_port: int, *, avoid: set[int] | None = None) -> int:
    """Return an available TCP port, preferring ``preferred_port`` if free."""
    import socket

    avoid = avoid or set()

    def _is_listening(port: int) -> bool:
        hosts = ["127.0.0.1"]
        if socket.has_ipv6:
            hosts.append("::1")
        for host in hosts:
            try:
                with socket.socket(socket.AF_INET6 if host == "::1" else socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.1)
                    if sock.connect_ex((host, port)) == 0:
                        return True
            except OSError:
                continue
        return False

    def _can_bind_all(port: int) -> bool:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", port))
        except OSError:
            return False

        if socket.has_ipv6:
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
                    sock.bind(("::1", port))
            except OSError:
                return False
        return True

    def _port_free(port: int) -> bool:
        if port in avoid:
            return False
        if _is_listening(port):
            return False
        return _can_bind_all(port)

    if _port_free(preferred_port):
        return preferred_port

    logging.info("Preferred port %s unavailable; selecting an alternative", preferred_port)

    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if _port_free(port):
            return port


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    logger = logging.getLogger(__name__)

    # Pick available ports
    bench_host_port = pick_host_port(DEFAULT_BENCH_SVC_PORT)
    rdp_host_port = pick_host_port(DEFAULT_RDP_HOST_PORT, avoid={bench_host_port})

    logger.info(
        "Starting VM (BenchSvc -> localhost:%s, RDP -> localhost:%s)",
        bench_host_port,
        rdp_host_port,
    )
    logger.info("Press Ctrl+C to stop the VM")

    # Create and start VM
    vm = VM(
        base_image_path=BASE_IMAGE_PATH,
        vm_runner_path=QEMU_SYSTEM_PATH,
        qemu_img_path=QEMU_IMG_PATH,
        bench_svc_host_port=bench_host_port,
        rdp_host_port=rdp_host_port,
        enable_qemu_vnc=False,
    )

    # Handle interrupt signal gracefully
    def signal_handler(sig, frame):
        logger.info("\nReceived interrupt signal, shutting down VM...")
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        with vm:
            logger.info("VM is running. Press Ctrl+C to stop.")
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Interrupted by user, shutting down...")
    except Exception as e:
        logger.error("Error running VM: %s", e, exc_info=True)
        raise


if __name__ == "__main__":
    main()
