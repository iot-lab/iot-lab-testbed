#!/usr/bin/env python3
"""PoE switch control script using pexpect.

Supports Cisco (and SG350), Juniper, and TP-Link T1500G switches
via SSH hop through the site host.

Usage:
  poe_control.py --type {cisco,sg350,juniper,tplink}
                 --switch <ip>
                 --action {start,stop,lldp,change_vlan}
                 --ports <port_ranges>  (e.g. "1-5 7 10-12")
                 [--stack <stack_num>]
                 [--vlan-new <vlan>]
                 [--vlan-old <vlan>]
                 [--user <user>]
                 [--password <password>]

Port ranges are space-separated, each element either a single port
number or a range "first-last".

The switch password can also be provided via the POE_PASSWORD
environment variable, which keeps it out of the process list.
"""

import argparse
import os
import sys
import pexpect


# ------------------------------------------------------------------
# Prompt regexps per switch type
# ------------------------------------------------------------------
# The Cisco prompt must match both user EXEC ('sw-1>', before 'en') and
# privileged/config modes ('sw-1#', 'sw-1(config)#').
PROMPTS = {
    'cisco':   r'sw.*[>#]|S0.*[>#]|st.*[>#]',
    'sg350':   r'sw.*[>#]|S0.*[>#]|st.*[>#]',
    'juniper': r'[\w.-]+@[\w.-]+[>#]',
    'tplink':  r'.*>$|.*#',
}

# The Cisco switches authenticate the site host root SSH key. Ignore any
# SSH agent so its keys do not trip MaxAuthTries before the host key file
# is offered; password auth stays as fallback.
# These old switches only speak legacy KEX/host-key/cipher algorithms that
# modern OpenSSH clients disable by default (same allowance already used
# for this generation of equipment in iotlab_ssh_config's 192.168.1.* block).
_CISCO_OPTS = (
    '-o IdentityAgent=none '
    '-o KexAlgorithms=+diffie-hellman-group1-sha1 '
    '-o HostKeyAlgorithms=+ssh-rsa '
    '-o PubkeyAcceptedAlgorithms=+ssh-rsa '
    '-o Ciphers=+aes128-cbc'
)

SSH_EXTRA_OPTS = {
    'cisco': _CISCO_OPTS,
    'sg350': _CISCO_OPTS,
    'tplink': (
        '-ociphers=+aes256-cbc '
        '-oHostKeyAlgorithms=+ssh-dss '
        '-oKexAlgorithms=+diffie-hellman-group1-sha1'
    ),
}


def _ranges_from_ports(ports):
    """Convert a list of port numbers to (first, last) pairs."""
    ports = sorted(int(p) for p in ports)
    if not ports:
        return []
    ports.append(None)  # sentinel
    ranges = []
    first = last = ports[0]
    for p in ports[1:]:
        if p is not None and p == last + 1:
            last = p
        else:
            ranges.append((first, last))
            if p is not None:
                first = last = p
    return ranges


def _expand_port_ranges(port_ranges_str):
    """Parse "1-5 7 10-12" into a flat list of ints."""
    ports = []
    for token in port_ranges_str.split():
        if '-' in token:
            a, b = token.split('-')
            ports.extend(range(int(a), int(b) + 1))
        else:
            ports.append(int(token))
    return ports


def _range_str(first, last):
    """Format a port range, a degenerate range as a single port."""
    if first == last:
        return str(first)
    return '{}-{}'.format(first, last)


def _sendline_hidden(child, text):
    """Send a line without copying it to the log (passwords)."""
    logfile = child.logfile
    child.logfile = None
    child.sendline(text)
    child.logfile = logfile


# ------------------------------------------------------------------
# Switch drivers
# ------------------------------------------------------------------

class CiscoSwitch:
    PROMPT = PROMPTS['cisco']
    CONF_EXTRA = ' t'

    def __init__(self, switch_ip, model='cisco', user=None, password=None):
        self.switch_ip = switch_ip
        self.model = model  # 'cisco' or 'sg350'
        self.password = password
        opts = SSH_EXTRA_OPTS.get(model, '')
        target = '{}@{}'.format(user, switch_ip) if user else switch_ip
        cmd = 'ssh {} {}'.format(opts, target).strip()
        self.child = pexpect.spawn(cmd, timeout=30, encoding='utf-8')
        self.child.logfile = sys.stdout
        # Answer the host-key and SSH password prompts, then settle on the
        # device prompt.
        while True:
            idx = self.child.expect([
                r'continue connecting \(yes/no.*\)\?',
                r'[Pp]assword:',
                self.PROMPT,
            ])
            if idx == 0:
                self.child.sendline('yes')
            elif idx == 1:
                _sendline_hidden(self.child, password or '')
            else:
                break
        self._enable()
        self._configure()

    def _enable(self):
        self.child.sendline('en')
        idx = self.child.expect(['Password:', self.PROMPT])
        if idx == 0:
            _sendline_hidden(self.child, self.password or '')
            self.child.expect(self.PROMPT)

    def _configure(self):
        self.child.sendline('conf{}'.format(self.CONF_EXTRA))
        self.child.expect(self.PROMPT)

    def _run(self, cmd):
        self.child.sendline(cmd)
        self.child.expect(self.PROMPT)

    def _interface_range(self, first, last, stack):
        rng = _range_str(first, last)
        if self.model == 'sg350':
            self._run('interface range Gi{}'.format(rng))
        else:
            self._run('interface range Gi{}/0/{}'.format(stack, rng))

    def poe_action(self, action, ports, stack=1):
        cmd = 'power inline auto' if action == 'start' else 'power inline never'
        for first, last in _ranges_from_ports(ports):
            self._interface_range(first, last, stack)
            self._run(cmd)
            self._run('exit')
        # Leave config mode without saving: PoE state must not persist
        # across switch reboots, and 'write memory' on the SG350 asks an
        # interactive (Y/N) confirmation that would hang the session.
        self._run('end')

    def close(self):
        self.child.close()


class JuniperSwitch:
    PROMPT = PROMPTS['juniper']
    LOGIN = 'iotlab'

    def __init__(self, switch_ip, password=None):
        self.switch_ip = switch_ip
        cmd = 'ssh {}@{}'.format(self.LOGIN, switch_ip)
        self.child = pexpect.spawn(cmd, timeout=40, encoding='utf-8')
        self.child.logfile = sys.stdout
        # Juniper always prompts for password when using local auth.
        # Empty string keeps the previous key-based behaviour.
        self.child.expect("{}@{}'s password:|Password:".format(self.LOGIN, switch_ip))
        _sendline_hidden(self.child, password or '')
        self.child.expect(self.PROMPT)

    def _run(self, cmd):
        self.child.sendline(cmd)
        self.child.expect(self.PROMPT)

    def _commit(self):
        self._run('commit')

    def _exit(self):
        self._run('exit')

    def poe_action(self, action, ports, stack=1, vlan_new=None, vlan_old=None):
        self._run('configure')
        for port in sorted(int(p) for p in ports):
            if action == 'start':
                self._run('delete poe interface ge-0/0/{} disable'.format(port))
            elif action == 'stop':
                self._run('set poe interface ge-0/0/{} disable'.format(port))
            elif action == 'change_vlan':
                self._run('edit interface ge-0/0/{}'.format(port))
                self._run('set description "iotlab nodes"')
                self._run('edit unit 0 family ethernet-switching')
                self._run('set vlan members {}'.format(vlan_new))
                self._run('delete vlan members {}'.format(vlan_old))
                self._run('top')
                self._run('edit protocols vstp')
                self._run('set vlan {} interface ge-0/0/{} edge'.format(vlan_new, port))
                self._run('delete vlan {} interface ge-0/0/{}'.format(vlan_old, port))
                self._run('top')
        self._commit()
        self._exit()

    def show_lldp_neighbors(self):
        buf = ''
        self.child.sendline('show lldp neighbors')
        while True:
            i = self.child.expect([r'---\(more\)---', self.PROMPT])
            buf += self.child.before
            if i == 1:
                break
            self.child.sendline(' ')
        print(buf)

    def close(self):
        self.child.close()


class TPLinkSwitch:
    PROMPT = PROMPTS['tplink']

    def __init__(self, switch_ip, password=None):
        self.switch_ip = switch_ip
        opts = SSH_EXTRA_OPTS['tplink']
        cmd = 'ssh {} {}'.format(opts, switch_ip)
        self.child = pexpect.spawn(cmd, timeout=30, encoding='utf-8')
        self.child.logfile = sys.stdout
        # Key authentication (root key of the site host), or the switch
        # password when the switch asks for one
        idx = self.child.expect([r'[Pp]assword:', self.PROMPT])
        if idx == 0:
            _sendline_hidden(self.child, password or '')
            self.child.expect(self.PROMPT)
        self.child.sendline('en\r')
        self.child.expect(self.PROMPT)
        self.child.sendline('conf\r')
        self.child.expect(self.PROMPT)

    def _run(self, cmd):
        self.child.sendline(cmd + '\r')
        self.child.expect(self.PROMPT)

    def poe_action(self, action, ports, stack=1):
        poe_cmd = ('power inline supply enable' if action == 'start'
                   else 'power inline supply disable')
        for first, last in _ranges_from_ports(ports):
            self._run('interface range gigabitEthernet {}/0/{}'.format(
                stack, _range_str(first, last)))
            self._run(poe_cmd)
            self._run('exit')

    def close(self):
        self.child.close()


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description='PoE switch control via pexpect')
    parser.add_argument('--type', required=True,
                        choices=['cisco', 'sg350', 'juniper', 'tplink'])
    parser.add_argument('--switch', required=True, help='Switch IP address')
    parser.add_argument('--action', required=True,
                        choices=['start', 'stop', 'lldp', 'change_vlan'])
    parser.add_argument('--ports',
                        help='Space-separated ports or ranges, e.g. "1-5 7 10"')
    parser.add_argument('--stack', type=int, default=1)
    parser.add_argument('--vlan-new', help='New VLAN id (change_vlan action)')
    parser.add_argument('--vlan-old', help='Old VLAN id (change_vlan action)')
    parser.add_argument('--user', help='SSH login user for the switch')
    parser.add_argument('--password',
                        help='Switch password (or POE_PASSWORD env variable)')
    args = parser.parse_args()

    switch_type = args.type
    password = args.password or os.environ.get('POE_PASSWORD') or None

    if switch_type in ('cisco', 'sg350'):
        switch = CiscoSwitch(args.switch, model=switch_type,
                             user=args.user, password=password)
    elif switch_type == 'juniper':
        switch = JuniperSwitch(args.switch, password=password)
    elif switch_type == 'tplink':
        switch = TPLinkSwitch(args.switch, password=password)
    else:
        print('Unknown switch type: {}'.format(switch_type), file=sys.stderr)
        sys.exit(1)

    try:
        if args.action == 'lldp':
            if not hasattr(switch, 'show_lldp_neighbors'):
                print('{} does not support LLDP neighbor display'.format(switch_type),
                      file=sys.stderr)
                sys.exit(1)
            switch.show_lldp_neighbors()
        else:
            if not args.ports:
                print('--ports is required for this action', file=sys.stderr)
                sys.exit(1)
            ports = _expand_port_ranges(args.ports)
            if not ports:
                print('No ports specified', file=sys.stderr)
                sys.exit(1)
            kwargs = {'stack': args.stack}
            if args.action == 'change_vlan':
                kwargs['vlan_new'] = args.vlan_new
                kwargs['vlan_old'] = args.vlan_old
            switch.poe_action(args.action, ports, **kwargs)
    finally:
        switch.close()


if __name__ == '__main__':
    main()
