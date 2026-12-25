#!/usr/bin/env python3
"""
TelegrafPy Quick Start Script
Helps users get started with TelegrafPy quickly
"""

import sys
import os
import subprocess
import argparse

def check_dependencies():
    """Check if required dependencies are installed"""
    print("🔍 Checking dependencies...")

    missing = []

    # Core dependencies
    try:
        import toml
        print("✅ toml - OK")
    except ImportError:
        print("❌ toml - MISSING")
        missing.append("toml")

    try:
        import psutil
        print("✅ psutil - OK")
    except ImportError:
        print("❌ psutil - MISSING")
        missing.append("psutil")

    # Optional dependencies
    optional_deps = {
        'numpy': 'ML Extension',
        'sklearn': 'ML Extension',
        'fastapi': 'Web API Extension',
        'boto3': 'AWS Cloud Extension',
        'pysnmp': 'SNMP Input Plugin',
        'paho.mqtt': 'MQTT Input Plugin',
        'requests': 'HTTP Input Plugin',
        'influxdb': 'InfluxDB Output Plugin',
        'elasticsearch': 'Elasticsearch Output Plugin',
        'redis': 'Redis Output Plugin'
    }

    for dep, feature in optional_deps.items():
        try:
            __import__(dep)
            print(f"✅ {dep} - OK ({feature})")
        except ImportError:
            print(f"⚠️  {dep} - MISSING ({feature})")

    if missing:
        print(f"\n❌ Missing required dependencies: {', '.join(missing)}")
        print("Install with: pip install " + " ".join(missing))
        return False

    print("\n✅ All required dependencies are available!")
    return True

HERE = os.path.dirname(os.path.abspath(__file__))  # agent.py is next to this file, also when installed

# Used when the sample configurations are not there: they are not part of an installed package
STARTER_CONFIG = """\
[global]
interval = 5

[inputs.cpu]

[inputs.ram]

[outputs.console]
"""

def run_agent(*args):
    return subprocess.run([sys.executable, os.path.join(HERE, 'agent.py'), *args]).returncode

def validate_config(config_path):
    """Check the settings of every plugin without starting anything"""
    print(f"🔍 Validating configuration: {config_path}", flush=True)
    return run_agent('--config', config_path, '--validate-config') == 0

def list_configurations():
    """List available configuration templates"""
    if not os.path.isdir('config'):
        print("📋 No config folder here. The templates are in the source code:")
        print("   https://github.com/cemakpolat/telegrafpy/tree/main/config")
        return
    print("📋 Available configuration templates:")

    configs = {
        'system_basic.toml': 'Basic system monitoring (beginner)',
        'ml.toml': 'Machine learning anomaly detection',
        'streaming.toml': 'Real-time stream processing',
        'web_api.toml': 'Read-only web API',
        'cloud.toml': 'AWS cloud monitoring',
        'production.toml': 'Full production setup'
    }

    for config, description in configs.items():
        config_path = f"config/{config}"
        status = "✅" if os.path.exists(config_path) else "❌"
        print(f"  {status} {config} - {description}")

def main():
    parser = argparse.ArgumentParser(description='TelegrafPy Quick Start')
    parser.add_argument('--config', '-c',
                       help='Configuration file to use (default: config/system_basic.toml, or a new '
                            'telegrafpy.toml if there is no config folder)')
    parser.add_argument('--list-configs', '-l', action='store_true',
                       help='List available configurations')
    parser.add_argument('--check-deps', '-d', action='store_true',
                       help='Check dependencies only')
    parser.add_argument('--validate-only', '-v', action='store_true',
                       help='Validate configuration only')
    parser.add_argument('--dry-run', action='store_true',
                       help='Validate and show what would run without actually running')

    args = parser.parse_args()

    print("🚀 TelegrafPy Quick Start")
    print("=" * 40)

    if args.list_configs:
        list_configurations()
        return

    if args.check_deps:
        return 0 if check_dependencies() else 1

    # Check dependencies first
    if not check_dependencies():
        print("\n💡 Install missing dependencies and try again")
        return 1

    if not args.config:
        args.config = 'config/system_basic.toml'
        if not os.path.exists(args.config):
            args.config = 'telegrafpy.toml'
            if not os.path.exists(args.config):
                with open(args.config, 'w', encoding='utf-8') as f:
                    f.write(STARTER_CONFIG)
                print(f"📝 Created {args.config}: shows CPU and memory in this window. Edit it as you like")

    # Validate configuration
    if not validate_config(args.config):
        print("\n💡 Fix configuration errors and try again")
        return 1

    if args.validate_only:
        print("✅ Configuration is ready to use!")
        return

    if args.dry_run:
        print(f"✅ Nothing was started. This would start it: telegrafpy --config {args.config}")
        return

    # Run TelegrafPy
    print(f"\n🎯 Configuration: {args.config}")
    print("🔧 Starting TelegrafPy...")
    print("   Press Ctrl+C to stop", flush=True)

    try:
        return run_agent('--config', args.config)
    except KeyboardInterrupt:
        print("\n🛑 TelegrafPy stopped by user")

if __name__ == "__main__":
    sys.exit(main())
