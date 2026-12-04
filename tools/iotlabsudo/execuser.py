#! /usr/bin/env python3
# -*- coding:utf-8 -*-
"""Wraps program to execute run it as SUDO_USER.

usage: execuser.py [-h] [--path PATH] [--cap-net-admin]
                   prog [args [args ...]]

positional arguments:
  prog                 program path
  args                 program arguments

optional arguments:
  -h, --help           show this help message and exit
  --path PATH          Use PATH
  --cap-net-admin      Set capability inheritable net admin
"""

import os
import sys
import pwd
import subprocess
import argparse

import prctl

PARSER = argparse.ArgumentParser()

PARSER.add_argument('prog', help='program path')
PARSER.add_argument('--path', metavar='PATH', help='Use PATH')
PARSER.add_argument('--cap-net-admin', action='store_true',
                    help='Set capability inheritable net admin')
PARSER.add_argument('--cap-net-raw', action='store_true',
                    help='Set capability inheritable net admin')

PARSER.add_argument('args', nargs='*', help='program arguments')


def check_root():
    """Check user is root."""
    if os.getuid() == 0:
        return
    print('Run the program as root using sudo', file=sys.stderr)
    sys.exit(1)


def set_cap_inheritable_net_admin():
    """Set capability inheritable 'cap_net_admin'."""
    prctl.cap_inheritable.net_admin = True


def set_cap_inheritable_net_raw():
    """Set capability inheritable 'cap_net_raw'."""
    prctl.cap_inheritable.net_raw = True


def set_original_user():
    """Switch to the original calling user."""
    # Querry user infos
    current_user = pwd.getpwuid(os.getuid()).pw_name
    user = original_user()

    print("Switch from '%s' to '%s'" % (current_user, user))

    os.setuid(pwd.getpwnam(user).pw_uid)


def original_user():
    """Get the original user calling sudo.

    'SUDO_USER' is safe to use as NOSETENV is set in sudoers, either it could
    be overwritten.
    Was using `logname` before but it does not work with tmux/screen.
    """
    return subprocess.check_output(
        'echo $SUDO_USER', shell=True
    ).decode().strip()


def exec_prog(prog, args, path=None):
    """Execute the given program. If `path` is None, use ''."""
    arguments = [prog] + list(args)

    path = path or ''
    environ = os.environ.copy()
    environ['PATH'] = path

    return os.execve(prog, arguments, environ)


def execuserargs(args, path=None, cap_net_admin=False, cap_net_raw=False):
    """Argument to call execuser. Requires 'iotlabsudo' to be in PYTHONPATH."""
    exec_arguments = [sys.executable, '-m', 'iotlabsudo.execuser']

    if path is not None:
        exec_arguments.extend(('--path', str(path)))
    if cap_net_admin:
        exec_arguments.extend(('--cap-net-admin',))
    if cap_net_raw:
        exec_arguments.extend(('--cap-net-raw',))
    exec_arguments.extend(('--',))

    exec_arguments.extend(args)

    return exec_arguments


def main():
    """Execute given program as original calling user.

    Allows setting cap-net-admin, cap-net-raw.
    """
    opts = PARSER.parse_args()

    check_root()

    if opts.cap_net_admin:
        set_cap_inheritable_net_admin()
    if opts.cap_net_raw:
        set_cap_inheritable_net_raw()

    set_original_user()

    return exec_prog(opts.prog, opts.args, opts.path)


if __name__ == '__main__':
    sys.exit(main())
