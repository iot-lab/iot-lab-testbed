#! /usr/bin/env python3
# -*- coding:utf-8 -*-

"""
'tunslip6' wrapper that checks parameter and drops root permissions to execute
correcly as the calling user.
"""

import os
import sys
import subprocess
import argparse

import iotlabsudo.execuser
import iotlabsudo.ipv6

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
BIN = os.path.join(SCRIPT_DIR, 'bin')
TUNSLIP = os.path.join(BIN, 'tunslip6')


VERBOSITY = '''\
verbosity level:
    -v 0         No messages
    -v 1         Encapsulated SLIP debug messages (default)
    -v 2         Printable strings after they are received
    -v 3         Printable strings and SLIP packet notifications
    -v 4         All printable characters as they are received
    -v 5         All SLIP packets in hex
'''


class PrintTunslip6Help(argparse.Action):  # pylint: disable=I0011,R0903
    """ Print real tunslip6 help arparse action """
    def __call__(self, parser, namespace, values, option_string=None):
        print('')
        print('##### Original tunslip6 help message #####')
        print('')
        help_message = subprocess.Popen(TUNSLIP + ' -h', shell=True,
                                        stdout=subprocess.PIPE).stdout.read()
        print(help_message)
        print('')
        print('##### End of original tunslip6 help message #####')
        print('')
        print("Run with '--help' to get '%s' usage help" % sys.argv[0])
        print('')
        sys.exit(0)


def parse_arguments():
    """ Parse the tunslip6 arguments """
    parser = argparse.ArgumentParser(
        add_help=False, epilog=VERBOSITY,
        formatter_class=argparse.RawDescriptionHelpFormatter)

    # Help options
    parser.add_argument("--help", action="help",
                        help="show this help message and exit")
    # nargs=argparse.REMAINDER makes argparse stop parsing other args
    parser.add_argument("-h", action=PrintTunslip6Help,
                        default=argparse.SUPPRESS, nargs=argparse.REMAINDER,
                        help="Display tunslip6 help and exit")

    # Optional arguments
    parser.add_argument("-L", dest="-L", action='store_true',
                        default=argparse.SUPPRESS,
                        help="Log output format (adds time stamps)")

    parser.add_argument("-d", dest="-d", metavar="BASEDELAY", type=int,
                        action='store', default=argparse.SUPPRESS,
                        help='''
    Minimum delay between outgoing SLIP packets.
    Actual delay is BASEDELAY*(#6LowPAN fragments) milliseconds.
    Basic '-d 10'
    ''')

    parser.add_argument("-v", dest="-v", type=int, choices=[0, 1, 2, 3, 4, 5],
                        default=1, help="Verbosity level")

    parser.add_argument("-t", dest="-t", metavar="TUNDEV",
                        help="Name of interface (default tap0 or tun0)")

    #
    # tunslip6 required configuration
    #
    parser.add_argument("-a", dest="-a", metavar="ADDR", required=True,
                        help="node address")
    parser.add_argument("-p", dest="-p", metavar="PORT", default="20000",
                        help="node connection port (default 20000)")
    parser.add_argument("ipaddress", help="example: 'aaaa::1/64'")

    script_args = parser.parse_args()
    arg_dict = vars(script_args)
    ip_address = arg_dict.pop('ipaddress')

    #
    # reformatted arguments
    #
    tunslip_args = []

    # verbosity, default = 1
    tunslip_args.append("-v" + str(arg_dict.pop('-v')))

    #
    # add all other elements
    #
    for opt, value in arg_dict.items():
        # all arguments != ipaddress should have a 'dest' in the form '-value'
        assert opt[0] == '-', "Add a '-' to all 'dest' of arguments, error"

        if value is None:
            continue  # undefined options without default value, -t
        if value == bool(True):  # should be boolean 'True'
            # arguments without values
            tunslip_args.append(opt)
        else:
            tunslip_args.extend([opt, str(value)])

    tunslip_args.append(ip_address)

    return tunslip_args, ip_address


def main():
    """ Run tunslip with safe parsed arguments as original user
     * Check parameters
     * Set capabilities
     * Run as original user
     * Call tunslip
    """

    tunslip_args, ip_network = parse_arguments()

    # Fail first on root
    iotlabsudo.execuser.check_root()

    # Validate network
    try:
        iotlabsudo.ipv6.check_network_is_free(ip_network)
    except ValueError as err:
        print('Invalid prefix {}\n{}'.format(ip_network, err),
              file=sys.stderr)
        sys.exit(1)

    iotlabsudo.execuser.set_cap_inheritable_net_admin()
    iotlabsudo.execuser.set_original_user()

    print('Calling tunslip:\n\t\'tunslip6 {}\''.format(tunslip_args))
    path = BIN + ':' + os.environ['PATH']
    return iotlabsudo.execuser.exec_prog(TUNSLIP, tunslip_args, path)


if __name__ == '__main__':
    sys.exit(main())
