#!/usr/bin/env python3
"""Check a configuration file without starting anything: python validate_config.py <config_file>
The same as: telegrafpy --config <config_file> --validate-config"""

import sys

import agent


def main():
    if len(sys.argv) != 2:
        print("Usage: python validate_config.py <config_file>")
        sys.exit(1)
    sys.argv[1:] = ["--config", sys.argv[1], "--validate-config"]
    agent.cli()


if __name__ == "__main__":
    main()
