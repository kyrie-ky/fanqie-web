#!/usr/bin/env python3
"""Install/uninstall a user launchd job. Run on macOS after creating .venv."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

LABEL = 'local.fanqie.daily-radar'


def make_plist(root):
    return {
        'Label': LABEL,
        'ProgramArguments': [str(root / '.venv/bin/python'), '-X', 'utf8', str(root / 'fanqie_daily.py'), 'run', '--extra-targets', str(root / 'config/extra_targets.json')],
        'WorkingDirectory': str(root),
        'StartCalendarInterval': {'Hour': 9, 'Minute': 0},
        'RunAtLoad': False,
        'ProcessType': 'Background',
        'StandardOutPath': str(root / 'logs/launchd.stdout.log'),
        'StandardErrorPath': str(root / 'logs/launchd.stderr.log'),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uninstall', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('This installer must run on macOS.')
    root = Path(__file__).resolve().parent
    py = root / '.venv/bin/python'
    target = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    domain = f'gui/{os.getuid()}'
    if args.uninstall:
        if target.exists():
            subprocess.run(['launchctl', 'bootout', domain, str(target)], check=False)
            target.unlink()
        print('User launchd job removed.')
        return
    if not py.is_file():
        parser.error('Create .venv and install the requirements first.')
    if target.exists():
        parser.error(f'Job exists: {target}. Inspect it or run --uninstall first.')
    target.parent.mkdir(parents=True, exist_ok=True)
    (root / 'logs').mkdir(exist_ok=True)
    target.write_bytes(plistlib.dumps(make_plist(root), sort_keys=False))
    subprocess.run(['plutil', '-lint', str(target)], check=True)
    subprocess.run(['launchctl', 'bootstrap', domain, str(target)], check=True)
    subprocess.run(['launchctl', 'print', domain + '/' + LABEL], check=True)
    print('Installed for 09:00 computer local time. The user session must be logged in.')


if __name__ == '__main__':
    main()
