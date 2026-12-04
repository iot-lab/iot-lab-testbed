#! /usr/bin/env python3
# -*- coding:utf-8 -*-
"""
'tunslip6' wrapper that drops root permissions to execute
correcly as the calling user.
"""

import os
import sys

import iotlabsudo.execuser
import iotlabsudo.ipv6


SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
BIN = os.path.join(SCRIPT_DIR, 'bin')
TUNSLIP = os.path.join(BIN, 'tunslip6')


def main():
    """Call tunslip6 as regular user."""

    # Fail first on root
    iotlabsudo.execuser.check_root()
    iotlabsudo.execuser.set_cap_inheritable_net_admin()
    iotlabsudo.execuser.set_original_user()

    print('Calling tunslip:\n\t\'tunslip6 {0}\''.format(sys.argv[1:]))
    path = BIN + ':' + os.environ['PATH']
    return iotlabsudo.execuser.exec_prog(TUNSLIP, sys.argv[1:], path)


if __name__ == '__main__':
    sys.exit(main())
