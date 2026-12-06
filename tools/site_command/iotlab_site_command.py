#!/usr/bin/env python3
"""Forced command of the site manager ssh key on the site host: runs one of
the commands the site manager may run as root, nothing else.

Installed as /usr/local/bin/iotlab-site-command (install_site_command), in
the authorized_keys of root with restrict,command=. The command comes from
SSH_ORIGINAL_COMMAND:

    on|off|cycle <node>                          iotlab-node-power
    user-image pull <user> <exp_id> <flavour> <reference> [<max size>]  iotlab-user-image

    ssh -p 2222 root@<site host> cycle jetson-nano-1
    ssh -p 2222 root@<site host> user-image pull jdoe 4242 jetson-orin docker.io/jdoe/image:1

Each command checks its own arguments. Returns 2 on a refused command.
"""

from __future__ import annotations

import os
import shlex
import sys
from typing import Optional

NODE_POWER = "/usr/local/bin/iotlab-node-power"
USER_IMAGE = "/usr/local/bin/iotlab-user-image"

POWER_ACTIONS = ("on", "off", "cycle")
USAGE = ("expected: <on|off|cycle> <node> "
         "or user-image pull <user> <exp_id> <flavour> <reference>")


def command_argv(ssh_command: Optional[str]) -> list[str]:
    """argv of the command to run

    >>> command_argv('cycle jetson-nano-1')
    ['/usr/local/bin/iotlab-node-power', 'cycle', 'jetson-nano-1']
    >>> command_argv('user-image pull jdoe 4242 jetson-orin docker.io/jdoe/image:1')
    ['/usr/local/bin/iotlab-user-image', 'pull', 'jdoe', '4242', 'jetson-orin', 'docker.io/jdoe/image:1']
    >>> command_argv('user-image rm -rf /')
    Traceback (most recent call last):
    ValueError: expected: <on|off|cycle> <node> or user-image pull <user> <exp_id> <flavour> <reference>
    >>> command_argv('bash')
    Traceback (most recent call last):
    ValueError: expected: <on|off|cycle> <node> or user-image pull <user> <exp_id> <flavour> <reference>
    >>> command_argv(None)
    Traceback (most recent call last):
    ValueError: expected: <on|off|cycle> <node> or user-image pull <user> <exp_id> <flavour> <reference>
    """
    try:
        args = shlex.split(ssh_command or "")
    except ValueError:
        raise ValueError(USAGE) from None
    if len(args) == 2 and args[0] in POWER_ACTIONS:
        return [NODE_POWER, *args]
    if len(args) in (6, 7) and args[:2] == ["user-image", "pull"]:
        return [USER_IMAGE, *args[1:]]
    raise ValueError(USAGE)


def main() -> int:
    """Run the command of SSH_ORIGINAL_COMMAND"""
    try:
        argv = command_argv(os.environ.get("SSH_ORIGINAL_COMMAND"))
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    # the commands run with explicit arguments, not the ssh command
    env = {key: value for key, value in os.environ.items() if key != "SSH_ORIGINAL_COMMAND"}
    os.execve(argv[0], argv, env)
    return 1  # not reached


if __name__ == "__main__":
    sys.exit(main())
