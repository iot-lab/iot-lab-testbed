"""Test of the Ansible callback on a playbook failing on this machine: a
fail task, no role."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

CALLBACKS = Path(__file__).resolve().parents[1] / "callbacks"
PLAYBOOK = """
- hosts: localhost
  connection: local
  gather_facts: false
  tasks:
    - name: Pull the images
      ansible.builtin.fail:
        msg: "{}"
"""


@pytest.mark.skipif(not shutil.which("ansible-playbook"), reason="no Ansible")
@pytest.mark.parametrize("message, expected", [
    ("manifest unknown", "Why: an image of the configuration"),
    ("something new", "Why: something new"),
])
def test_summary(tmp_path: Path, message: str, expected: str) -> None:
    playbook = tmp_path / "play.yml"
    playbook.write_text(PLAYBOOK.format(message))
    env = dict(os.environ, ANSIBLE_CALLBACK_PLUGINS=str(CALLBACKS),
               ANSIBLE_CALLBACKS_ENABLED="iotlab_local", ANSIBLE_LOCALHOST_WARNING="False")
    proc = subprocess.run(["ansible-playbook", "-i", "localhost,", str(playbook)], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True, timeout=60, check=False)
    assert proc.returncode == 2
    assert "What failed: Pull the images" in proc.stdout
    assert expected in proc.stdout
