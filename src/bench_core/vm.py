from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import IO, Optional

logger = logging.getLogger(__name__)

# Constants for VM configuration
# Firmware can live in UTM's app bundle or in the per-user cache directory,
# depending on the installed UTM version.
QEMU_EFI_CODE_FILENAME = "edk2-aarch64-secure-code.fd"
QEMU_RESOURCE_DIR_CANDIDATES = (
    Path.home() / "Library/Containers/com.utmapp.UTM/Data/Library/Caches/qemu",
    Path("/Applications/UTM.app/Contents/Resources/qemu"),
)
QEMU_BIOS_PATH_ENV = "BENCH_QEMU_BIOS_PATH"
QEMU_EFI_CODE_PATH_ENV = "BENCH_QEMU_EFI_CODE_PATH"
# EFI vars file size (64MB, matches the firmware expectation)
EFI_VARS_SIZE_MB = 64
VM_UUID = "155F5F0E-86FA-41F7-A3CE-B67AFD2C1685"
VM_MAC_ADDR = "16:8F:BD:7A:11:4D"


def _resolve_qemu_firmware_paths() -> tuple[Path, Path]:
    bios_override = os.environ.get(QEMU_BIOS_PATH_ENV)
    efi_override = os.environ.get(QEMU_EFI_CODE_PATH_ENV)

    if efi_override:
        efi_code_path = Path(efi_override).expanduser()
        if not efi_code_path.exists():
            raise FileNotFoundError(
                f"QEMU EFI code not found at {efi_code_path} from ${QEMU_EFI_CODE_PATH_ENV}"
            )
    else:
        efi_code_path = next(
            (candidate / QEMU_EFI_CODE_FILENAME for candidate in QEMU_RESOURCE_DIR_CANDIDATES if (candidate / QEMU_EFI_CODE_FILENAME).exists()),
            None,
        )
        if efi_code_path is None:
            searched = ", ".join(str(candidate / QEMU_EFI_CODE_FILENAME) for candidate in QEMU_RESOURCE_DIR_CANDIDATES)
            raise FileNotFoundError(
                "QEMU EFI code not found. Looked for %s in: %s"
                % (QEMU_EFI_CODE_FILENAME, searched)
            )

    if bios_override:
        bios_path = Path(bios_override).expanduser()
        if not bios_path.exists():
            raise FileNotFoundError(f"QEMU BIOS path not found at {bios_path} from ${QEMU_BIOS_PATH_ENV}")
    else:
        bios_candidates = (efi_code_path.parent, *QEMU_RESOURCE_DIR_CANDIDATES)
        bios_path = next((candidate for candidate in bios_candidates if candidate.exists()), None)
        if bios_path is None:
            searched = ", ".join(str(candidate) for candidate in bios_candidates)
            raise FileNotFoundError(f"QEMU BIOS path not found. Looked in: {searched}")

    return bios_path.resolve(), efi_code_path.resolve()


class VM:
    def __init__(
        self,
        base_image_path: str | Path,
        vm_runner_path: str | Path,
        qemu_img_path: str | Path,
        *,
        bench_svc_host_port: int = 5000,
        rdp_host_port: int = 3389,
        vnc_host_port: int = 5900,
        novnc_proxy_path: str | Path | None = None,
        novnc_host_port: int = 6080,
        enable_qemu_vnc: bool = True,
        qemu_vnc_host: str = "0.0.0.0",
    ):
        self._base_image_path = Path(base_image_path).expanduser()
        self._vm_runner_path = Path(vm_runner_path)
        self._qemu_img_path = Path(qemu_img_path)
        self._bench_svc_host_port = bench_svc_host_port
        self._rdp_host_port = rdp_host_port
        self._vnc_host_port = vnc_host_port
        self._enable_qemu_vnc = enable_qemu_vnc
        self._qemu_vnc_host = qemu_vnc_host
        if self._enable_qemu_vnc:
            if self._vnc_host_port < 5900:
                raise ValueError("QEMU VNC display index must map to port >= 5900")
            self._qemu_vnc_display = self._vnc_host_port - 5900
        else:
            self._qemu_vnc_display = None
        self._novnc_host_port = novnc_host_port
        self._log_file_path: Path | None = None
        self._log_file_handle: IO[str] | None = None
        self._novnc_log_file_path: Path | None = None
        self._novnc_log_file_handle: IO[str] | None = None

        if not self._base_image_path.exists():
            raise FileNotFoundError(f"Base image not found at {self._base_image_path}")
        self._base_image_path = self._base_image_path.resolve()
        self._qemu_bios_path, self._qemu_efi_code_path = _resolve_qemu_firmware_paths()

        self._diff_image_path: Path | None = None
        self._efi_vars_path: Path | None = None
        self._process: subprocess.Popen | None = None
        self._novnc_process: subprocess.Popen | None = None
        self._qmp_socket_path: Path | None = None

        if novnc_proxy_path:
            self._novnc_proxy_exec = str(Path(novnc_proxy_path).expanduser())
        else:
            candidate = shutil.which("novnc_proxy") or shutil.which("websockify")
            self._novnc_proxy_exec = candidate

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()

    def start(self):
        """
        Creates a differencing disk and starts the VM.
        """
        self._diff_image_path = self._base_image_path.parent / f"diff_{int(time.time())}.qcow2"
        logger.info(f"Creating differencing disk at {self._diff_image_path}")
        try:
            subprocess.run(
                [
                    str(self._qemu_img_path),
                    "create",
                    "-f",
                    "qcow2",
                    "-F",
                    "qcow2",
                    "-b",
                    str(self._base_image_path),
                    str(self._diff_image_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            logger.error(
                "qemu-img failed to create differencing disk %s (base: %s): %s",
                self._diff_image_path,
                self._base_image_path,
                (exc.stderr or exc.stdout or "<no output>").strip(),
            )
            raise

        # Create fresh EFI vars file for this run.
        # Using a fresh file allows UEFI to auto-discover the Windows Boot Manager
        # without stale boot entries from UTM or previous configurations.
        self._efi_vars_path = self._base_image_path.parent / f"efi_vars_{int(time.time())}.qcow2"
        logger.info(f"Creating fresh EFI vars at {self._efi_vars_path}")
        try:
            subprocess.run(
                [
                    str(self._qemu_img_path),
                    "create",
                    "-f",
                    "qcow2",
                    str(self._efi_vars_path),
                    f"{EFI_VARS_SIZE_MB}M",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            logger.error(
                "qemu-img failed to create EFI vars %s: %s",
                self._efi_vars_path,
                (exc.stderr or exc.stdout or "<no output>").strip(),
            )
            raise

        logger.info("Starting VM...")
        logs_dir = self._base_image_path.parent / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        timestamp = int(time.time())
        self._log_file_path = logs_dir / f"qemu_{timestamp}.log"
        self._log_file_handle = self._log_file_path.open("w", encoding="utf-8")
        if self._novnc_proxy_exec:
            self._novnc_log_file_path = logs_dir / f"novnc_{timestamp}.log"
            self._novnc_log_file_handle = self._novnc_log_file_path.open("w", encoding="utf-8")
        logger.info("QEMU stdout/stderr will be written to %s", self._log_file_path)
        # These arguments are derived from your UTM VM's configuration.
        # SPICE and other UTM-specific integration options have been removed.
        # The main drive is replaced with our temporary differencing disk.
        # Networking is set to user-mode with port forwarding for the BenchSvc.
        hostfwd_entries = [
            f"hostfwd=tcp::{self._bench_svc_host_port}-:5000",
            f"hostfwd=tcp::{self._rdp_host_port}-:3389",
        ]
        if not self._enable_qemu_vnc:
            hostfwd_entries.append(
                f"hostfwd=tcp::{self._vnc_host_port}-:5900"
            )
        netdev_arg = ",".join([
            "user,id=net0",
            *hostfwd_entries,
        ])
        args = [
            str(self._vm_runner_path),
            "-L", str(self._qemu_bios_path),
            "-nodefaults",
            "-vga", "none",
            "-cpu", "host",
            "-machine", "virt",
            "-accel", "hvf",
            "-smp", "cpus=4,sockets=1,cores=4,threads=1",
            "-m", "4096",
            "-name", "Windows",
            "-uuid", VM_UUID,
            "-rtc", "base=localtime",

            # Firmware
            "-drive", f"if=pflash,format=raw,unit=0,file.filename={self._qemu_efi_code_path},file.locking=off,readonly=on",
            "-drive", f"if=pflash,format=qcow2,unit=1,file={self._efi_vars_path}",

            # Main disk (using the differencing image)
            "-device", f"nvme,drive=drive-main,serial=bench-run-{int(time.time())}",
            "-drive", f"if=none,media=disk,id=drive-main,file.filename={self._diff_image_path},discard=unmap,detect-zeroes=unmap",

            # Networking (user-mode with port forwarding)
            "-netdev",
            netdev_arg,
            "-device", f"virtio-net-pci,mac={VM_MAC_ADDR},netdev=net0",

            # Graphics and Input
            "-device", "virtio-gpu-pci",
            "-device", "ramfb",
            "-device", "qemu-xhci,id=usb-controller-0",
            "-device", "usb-tablet",
            "-device", "usb-kbd",

            # Other devices
            "-device", "virtio-rng-pci",

            # NOTE: TPM device has been removed for simplicity. Windows 11 may require it.
            # You may need to re-add arguments for a TPM device (e.g., -tpmdev, -device tpm-crb-device)
        ]
        
        # Add QMP socket for graceful shutdown control
        self._qmp_socket_path = logs_dir / f"qmp_{timestamp}.sock"
        args.extend([
            "-qmp", f"unix:{self._qmp_socket_path},server,nowait"
        ])
        if self._enable_qemu_vnc:

            args.extend(
                [
                    "-display",
                    "none",
                    "-vnc",
                    f"{self._qemu_vnc_host}:{self._qemu_vnc_display}",
                ]
            )
        else:
            args.extend([
                "-display",
                "cocoa,show-cursor=on",
            ])

        self._process = subprocess.Popen(
            args,
            stdout=self._log_file_handle,
            stderr=subprocess.STDOUT,
        )
        logger.info(
            "VM started with PID %s (BenchSvc -> localhost:%s, RDP -> localhost:%s)",
            self._process.pid,
            self._bench_svc_host_port,
            self._rdp_host_port,
        )
        if self._enable_qemu_vnc:
            logger.info(
                "QEMU VNC available at %s:%s (display %s)",
                self._qemu_vnc_host,
                self._vnc_host_port,
                self._qemu_vnc_display,
            )

        # If QEMU exits immediately (e.g., invalid device arguments), surface the failure early.
        time.sleep(2)
        if self._process.poll() is not None:
            return_code = self._process.returncode
            log_path = self._log_file_path
            self.stop()
            raise RuntimeError(
                "QEMU exited during startup with code %s; inspect %s for details"
                % (return_code, log_path if log_path else "QEMU output")
            )

        if self._novnc_proxy_exec:
            novnc_cmd = self._build_novnc_command()
            logger.info(
                "Starting noVNC proxy on localhost:%s using %s",
                self._novnc_host_port,
                Path(self._novnc_proxy_exec).name,
            )
            try:
                self._novnc_process = subprocess.Popen(
                    novnc_cmd,
                    stdout=self._novnc_log_file_handle or subprocess.DEVNULL,
                    stderr=self._novnc_log_file_handle or subprocess.DEVNULL,
                )
            except OSError as exc:
                logger.error("Failed to start noVNC proxy (%s): %s", self._novnc_proxy_exec, exc)
                self._novnc_process = None
        else:
            logger.info("noVNC proxy executable not found; skipping WebSocket proxy startup")

        # Wait for the VM to boot and the service to start
        logger.info("Waiting for VM to boot and service to be ready...")
        boot_start = time.time()
        self._wait_for_service_ready(
            host="localhost",
            port=self._bench_svc_host_port,
            timeout_seconds=90,
            poll_interval=2
        )
        boot_duration = time.time() - boot_start
        logger.info("VM service ready after %.1f seconds", boot_duration)
        
        # Give Windows a few seconds to stabilize after boot
        # This helps avoid race conditions with background processes (antivirus, indexing, etc.)
        stabilization_delay = 3.0
        logger.debug("Waiting %.1fs for system stabilization...", stabilization_delay)
        time.sleep(stabilization_delay)


    def stop(self):
        """
        Stops the VM and cleans up the differencing disk.
        Uses graceful ACPI shutdown first, then falls back to terminate/kill.
        """
        if self._process:
            if self._process.poll() is None:
                logger.info("Stopping VM gracefully...")
                shutdown_start = time.time()
                
                # Try graceful ACPI shutdown via QMP
                if self._qmp_socket_path and self._qmp_socket_path.exists():
                    if self._send_qmp_shutdown():
                        # Wait up to 20 seconds for graceful shutdown
                        try:
                            self._process.wait(timeout=20)
                            shutdown_duration = time.time() - shutdown_start
                            logger.info("VM shut down gracefully in %.1f seconds", shutdown_duration)
                        except subprocess.TimeoutExpired:
                            logger.warning("Graceful shutdown timed out after 20s, terminating...")
                            self._process.terminate()
                            try:
                                self._process.wait(timeout=10)
                            except subprocess.TimeoutExpired:
                                logger.warning("VM did not terminate, killing.")
                                self._process.kill()
                    else:
                        logger.warning("QMP shutdown command failed, terminating...")
                        self._process.terminate()
                        try:
                            self._process.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            logger.warning("VM did not terminate gracefully, killing.")
                            self._process.kill()
                else:
                    # No QMP socket, fall back to terminate
                    logger.info("No QMP socket available, using terminate...")
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        logger.warning("VM did not terminate gracefully, killing.")
                        self._process.kill()
                
                shutdown_duration = time.time() - shutdown_start
                logger.info("VM stopped (total shutdown time: %.1f seconds)", shutdown_duration)
            else:
                logger.info(
                    "VM already exited with code %s",
                    self._process.returncode,
                )
            self._process = None

        if self._diff_image_path and self._diff_image_path.exists():
            logger.info(f"Deleting differencing disk: {self._diff_image_path}")
            self._diff_image_path.unlink()
            self._diff_image_path = None

        if self._efi_vars_path and self._efi_vars_path.exists():
            logger.info(f"Deleting EFI vars: {self._efi_vars_path}")
            self._efi_vars_path.unlink()
            self._efi_vars_path = None

        if self._novnc_process:
            if self._novnc_process.poll() is None:
                logger.info("Stopping noVNC proxy...")
                self._novnc_process.terminate()
                try:
                    self._novnc_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    logger.warning("noVNC proxy did not terminate gracefully, killing.")
                    self._novnc_process.kill()
                logger.info("noVNC proxy stopped.")
            self._novnc_process = None

        if self._novnc_log_file_handle:
            self._novnc_log_file_handle.close()
            self._novnc_log_file_handle = None
        self._novnc_log_file_path = None
        
        # Clean up QMP socket
        if self._qmp_socket_path and self._qmp_socket_path.exists():
            try:
                self._qmp_socket_path.unlink()
            except OSError:
                pass
        self._qmp_socket_path = None

    def _send_qmp_shutdown(self) -> bool:
        """
        Send ACPI shutdown command via QMP socket.
        Returns True if command was sent successfully, False otherwise.
        """
        import json
        
        if not self._qmp_socket_path or not self._qmp_socket_path.exists():
            return False
        
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(5)
                sock.connect(str(self._qmp_socket_path))
                
                # Read QMP greeting
                greeting = sock.recv(4096)
                logger.debug("QMP greeting: %s", greeting.decode('utf-8', errors='ignore'))
                
                # Send qmp_capabilities command
                capabilities_cmd = {"execute": "qmp_capabilities"}
                sock.sendall(json.dumps(capabilities_cmd).encode() + b'\n')
                response = sock.recv(4096)
                logger.debug("QMP capabilities response: %s", response.decode('utf-8', errors='ignore'))
                
                # Send system_powerdown command (ACPI shutdown)
                powerdown_cmd = {"execute": "system_powerdown"}
                sock.sendall(json.dumps(powerdown_cmd).encode() + b'\n')
                response = sock.recv(4096)
                logger.debug("QMP powerdown response: %s", response.decode('utf-8', errors='ignore'))
                
                logger.info("ACPI shutdown signal sent via QMP")
                return True
        except (OSError, socket.timeout, json.JSONDecodeError) as e:
            logger.warning("Failed to send QMP shutdown command: %s", e)
            return False

    def _wait_for_service_ready(
        self,
        host: str,
        port: int,
        timeout_seconds: int = 90,
        poll_interval: float = 2.0
    ) -> None:
        """
        Poll the service healthcheck endpoint until it's ready or timeout.
        """
        import urllib.request
        import urllib.error
        
        url = f"http://{host}:{port}/healthz/desktop"
        deadline = time.time() + timeout_seconds
        attempt = 0
        
        while time.time() < deadline:
            attempt += 1
            try:
                # First check if port is open
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.settimeout(1)
                    if sock.connect_ex((host, port)) != 0:
                        # Port not open yet
                        time.sleep(poll_interval)
                        continue
                
                # Port is open, try HTTP healthcheck
                req = urllib.request.Request(url, method='GET')
                with urllib.request.urlopen(req, timeout=5) as response:
                    if response.status == 200:
                        logger.info("Service healthcheck succeeded (attempt %d)", attempt)
                        return
            except (urllib.error.URLError, ConnectionRefusedError, OSError) as e:
                if attempt % 5 == 0:  # Log every 5th attempt
                    logger.debug("Healthcheck attempt %d failed: %s", attempt, e)
            
            time.sleep(poll_interval)
        
        raise TimeoutError(
            f"Service at {url} did not become ready within {timeout_seconds} seconds"
        )

    def _build_novnc_command(self) -> list[str]:
        if not self._novnc_proxy_exec:
            raise RuntimeError("noVNC proxy executable not configured")

        exec_name = Path(self._novnc_proxy_exec).name.lower()
        target_host = self._qemu_vnc_host if self._enable_qemu_vnc else "localhost"
        vnc_target = f"{target_host}:{self._vnc_host_port}"
        if "novnc_proxy" in exec_name:
            return [
                self._novnc_proxy_exec,
                "--listen",
                str(self._novnc_host_port),
                "--vnc",
                vnc_target,
            ]
        if "websockify" in exec_name:
            return [
                self._novnc_proxy_exec,
                str(self._novnc_host_port),
                vnc_target,
            ]

        return [
            self._novnc_proxy_exec,
            str(self._novnc_host_port),
            vnc_target,
        ]
