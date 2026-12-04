#! /usr/bin/env python3
# -*- coding:utf-8 -*-

"""Wrapper to run script.
Wait for the experiment to be running, run script, and print return value.
On sigterm/sighup, send signal to the script process.

usage: run_script_wrapper.py [-h] [--name NAME] [--logfile LOGFILE]
                             [--user USER]
                             exp_id script

positional arguments:
  exp_id             experiment ID
  script             script path

optional arguments:
  -h, --help         show this help message and exit
  --name NAME        script print NAME
  --logfile LOGFILE  wrapper stdout and script stderr LOGFILE
  --user USER        use USER instead of USER env variable
"""

import os
import sys
import signal
import subprocess
import argparse
import time
import re

from iotlabcli import rest

PARSER = argparse.ArgumentParser()
PARSER.add_argument('exp_id', help='experiment ID', type=int)
PARSER.add_argument('script', help='script path')

PARSER.add_argument('--name', help='script name')
PARSER.add_argument('--logfile', help='wrapper and script stderr logfile')
PARSER.add_argument('--config-name', help='script config name',
                    dest='config_name')
PARSER.add_argument('--config-path', help='script config path',
                    dest='config_path')
PARSER.add_argument('--user', help='use user instead of USER env variable')


def _get_running_experiments(api):
    """Get running experiments."""
    return api.get_running_experiments()['items']


def try_wait_user_experiment(exp_id, user, timeout=300):
    """Try waiting for given exp_id/user to be Running.
    """
    # Non-authenticated access
    api = rest.Api("username", "password")
    exp_str = '{0}/{1}'.format(exp_id, user)
    start_time = time.time()
    while not time.time() > start_time + timeout:
        experiments = _get_running_experiments(api)
        if any(exp['id'] == exp_id for exp in experiments):
            print("Experiment '{0}' is Running".format(exp_str))
            return 0
        # Still wait
        time.sleep(5)
    err = "Experiment {0} is not Running and timeout is reached"
    raise RuntimeError(err.format(exp_str))


def _load_config_env(env, config_path):
    """Load config environment variables."""
    pattern = re.compile(r'''^([^=\s]+)+?=+?(?:["']*)(.+?)(?:["']*)$''',
                         re.UNICODE)
    with open(config_path, 'r') as file_handle:
        for line in file_handle:
            match = pattern.match(line)
            if match is not None:
                env[match.group(1).upper()] = match.group(2)


def _popen_with_exp_id(args, exp_id, config_path, **kwargs):
    """Run 'Popen' with environment variable EXP_ID."""
    env = os.environ.copy()
    env['EXP_ID'] = str(exp_id)
    if config_path is not None:
        _load_config_env(env, config_path)
    return subprocess.Popen(args, env=env, **kwargs)


# pylint: disable-msg=too-many-arguments
def run_script_log_stderr(script, exp_id, config_path=None,
                          config_name=None, name=None,
                          logfile=None):
    """Run given `script`, handle SIGTERM to wait for the process to return.

    :param script: script path
    :param name: optional name to print instead of basename(script)
    :param logfile: optional logfile to print messages and script stderr.

    On SIGTERM/SIGHUB, propagate sigterm to the script and keep waiting
    for the script to return.

    If `logfile` is provided, stderr stream is duplicated to it using `tee`.
    """
    pipe_stderr = subprocess.PIPE if logfile else None
    name = name or os.path.basename(script)
    print("Running script: '{0}'".format(name))
    if config_name:
        print("Using script config: '{0}'".format(config_name))

    script_proc = _popen_with_exp_id([script], exp_id, config_path,
                                     stderr=pipe_stderr)

    msg = ('Got kill signal,'
           ' sending SIGTERM to script and waiting for return...')
    _terminate_proc_on_signals(script_proc, msg, signal.SIGTERM,
                               signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

    if logfile:
        _blocking_tee(script_proc.stderr, logfile, sys.__stderr__)

    script_proc.wait()
    ret = script_proc.returncode

    print('Script returned: {0}'.format(ret))


def _terminate_proc_on_signals(proc, msg, kill_signal, *signals):
    """Print `msg` and call 'terminate' on `proc` on SIGTERM/SIGHUP signal."""
    def _sigterm(*_):
        print(msg)
        proc.send_signal(kill_signal)

    for sig in signals:
        signal.signal(sig, _sigterm)


def _blocking_tee(infd, logfile, outfd=None):
    """Tee `infd` to `logfile` and `outfd`.

    https://docs.python.org/2/library/subprocess.html#replacing-shell-pipeline
    """
    proc = subprocess.Popen(['tee', '-i', '-a', logfile],
                            stdin=infd, stdout=outfd)
    infd.close()
    # Blocking
    return proc.communicate()


def main():
    """Run given script with log. Also catch SIGTERM to get script answer."""
    opts = PARSER.parse_args()

    user = opts.user or os.environ['USER']
    if opts.logfile:
        sys.stdout = open(opts.logfile, 'a')

    try:
        try_wait_user_experiment(opts.exp_id, user)
    except RuntimeError:
        return 1

    run_script_log_stderr(opts.script, opts.exp_id,
                          config_path=opts.config_path,
                          config_name=opts.config_name,
                          name=opts.name, logfile=opts.logfile)
    print()  # newline

    return 0


if __name__ == '__main__':
    sys.exit(main())
