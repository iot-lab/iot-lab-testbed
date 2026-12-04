"""sudo password, checked before Ansible sees it: with a wrong password,
Ansible only fails with "Duplicate become password prompt"."""

from __future__ import annotations

import getpass
import shutil
from typing import Callable, Optional

from .runner import Runner, run

PASSWORD_TRIES = 3


class SudoError(Exception):
    """sudo can't be used, the message tells why"""


def sudo_command() -> str:
    """The classic sudo: Ansible doesn't recognize the prompt of sudo-rs
    (Ubuntu 25.10 and later), which installs it as sudo.ws beside it"""
    return "sudo.ws" if shutil.which("sudo.ws") else "sudo"


def password_accepted(password: str, runner: Runner = run,
                      sudo: Optional[str] = None) -> bool:
    """True if sudo accepts this password"""
    sudo = sudo or sudo_command()
    runner([sudo, "-k"])
    return runner([sudo, "-S", "-p", "", "-v"], stdin=f"{password}\n").ok


def ask_password(runner: Runner = run,
                 prompt: Callable[[str], str] = getpass.getpass) -> Optional[str]:
    """The sudo password of the user, checked. None if sudo needs none."""
    sudo = sudo_command()
    if not shutil.which(sudo):
        raise SudoError(f"{sudo} is not installed: install the sudo package")
    # In a new session, as the processes of Ansible: the sudo authentication
    # cached in this terminal doesn't count there
    if runner(["setsid", "--wait", sudo, "-n", "true"]).ok:
        return None
    for _ in range(PASSWORD_TRIES):
        password = prompt("Password of your account on this machine (sudo): ")
        if password_accepted(password, runner, sudo):
            return password
        print("Wrong password, or your account can't use sudo.")
    raise SudoError(
        "sudo refused the password 3 times.\n"
        "Fix: use the password of your login on this machine, not an IoT-LAB "
        "one, and check that your account can use sudo: sudo -v")
