#! /usr/bin/env python3
# -*- coding:utf-8 -*-

"""Just a script that does fake work and on sigterm does a fake cleanup."""


import os
import sys
import time
import signal


def do_work():
    """Actual script work."""
    i = 0
    while True:
        print('Working... %i' % i)  # only on stdout
        time.sleep(1)
        i += 1


def do_cleanup():
    """Do run the post script cleanup."""
    for i in range(5, 0, -1):
        _log('Cleanup %s' % i)  # On stdout and STDERR
        time.sleep(1)


def main():
    """Do so work, and on sigterm/sigint, run cleanup."""
    _log('Starting script for EXP_ID:%s' % os.environ['EXP_ID'])
    _log('sys.argv: %r' % sys.argv)

    signal.signal(signal.SIGTERM, _keyboard_interrupt_on_sigterm)
    signal.signal(signal.SIGHUP, _keyboard_interrupt_on_sigterm)
    try:
        do_work()
    except KeyboardInterrupt:
        pass
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)

    do_cleanup()
    return 0


def _log(msg):
    """Log both on stdout and on stderr."""
    print(msg, file=sys.stdout)
    print("{} (stderr)".format(msg), file=sys.stderr)


def _keyboard_interrupt_on_sigterm(*_):
    """Raises KeyboardInterrupt"""
    _log('Sigterm')
    raise KeyboardInterrupt


if __name__ == '__main__':
    sys.exit(main())
