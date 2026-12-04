"""Known failures of the playbooks: why they happen and what to do, for the
users who don't know Ansible, Docker or the services of the testbed."""

from __future__ import annotations

import re
from typing import Optional

# Regular expression on the error, why, fix
KNOWN_FAILURES: tuple[tuple[str, str, str], ...] = (
    (r"Duplicate become password prompt|incorrect sudo password|Incorrect sudo",
     "sudo refused the password",
     "use the password of your login on this machine"),
    (r"Cannot connect to the Docker daemon|docker\.sock.*(refused|no such file)",
     "the Docker service is not running",
     "sudo systemctl start docker"),
    (r"permission denied.*docker\.sock",
     "your account can't use Docker",
     "sudo usermod -aG docker $USER, then log in again"),
    (r"manifest unknown|manifest for .* not found|pull access denied",
     "an image of the configuration doesn't exist on Docker Hub",
     "check the tags in conf/local/local.yml"),
    (r"Temporary failure in name resolution|Could not resolve host|"
     r"dial tcp.*(timeout|no such host)|TLS handshake timeout",
     "this machine can't reach the internet",
     "check your network connection, then run the command again"),
    (r"[Nn]o space left on device",
     "the disk is full",
     "free some space: docker system prune, or set iotlab_dir on a larger disk"),
    (r"address already in use|port is already allocated",
     "a program of this machine already uses a port of the testbed",
     "find it with: sudo ss -tulpn, and stop it"),
    (r"Could not find or access|No such file or directory.*local\.yml",
     "a file of the configuration is missing",
     "cp conf/local/local.yml.example conf/local/local.yml, then edit it"),
    (r"Wait for OAR (server|frontend) container",
     "the OAR services don't answer, containers of an earlier session may be in the way",
     "./iotlab-local stop, then ./iotlab-local setup; ./iotlab-local logs oar-server "
     "if it comes back"),
    (r"nmcli|NetworkManager",
     "NetworkManager refused the configuration of the nodes interface",
     "check nodes_interface in conf/local/local.yml: nmcli device status"),
)


def explain(error: str) -> Optional[tuple[str, str]]:
    """Why and fix of a known failure, None for an unknown one"""
    for pattern, why, fix in KNOWN_FAILURES:
        if re.search(pattern, error):
            return why, fix
    return None
