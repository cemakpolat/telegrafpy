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

def validate_config(config_path):
    """Validate configuration file"""
    print(f"🔍 Validating configuration: {config_path}")

    if not os.path.exists(config_path):
        print(f"❌ Configuration file not found: {config_path}")
        return False

    try:
        result = subprocess.run([
            sys.executable, 'validate_config.py', config_path
        ], capture_output=True, text=True)

        if result.returncode == 0:
            print("✅ Configuration is valid")
            return True
        else:
            print("❌ Configuration has errors:")
            print(result.stdout)
            print(result.stderr)
            return False
    except Exception as e:
        print(f"❌ Error validating config: {e}")
        return False

def list_configurations():
    """List available configuration templates"""
    print("📋 Available configuration templates:")

    configs = {
        'telegraf_basic.toml': 'Basic system monitoring (beginner)',
        'phase2_ml_config.toml': 'Machine learning anomaly detection',
        'phase2_streaming_config.toml': 'Real-time stream processing',
        'phase2_web_config.toml': 'Web API management interface',
        'phase2_cloud_config.toml': 'AWS cloud monitoring',
        'production_config.toml': 'Full production setup'
    }

    for config, description in configs.items():
        config_path = f"config/{config}"
        status = "✅" if os.path.exists(config_path) else "❌"
        print(f"  {status} {config} - {description}")

def run_telegrafpy(config_path, dry_run=False):
    """Run TelegrafPy with specified configuration"""
    print(f"🚀 Starting TelegrafPy with {config_path}")

    cmd = [sys.executable, 'main_v2.py', '--config', config_path]
    if dry_run:
        cmd.append('--dry-run')

    try:
        subprocess.run(cmd)
    except KeyboardInterrupt:
        print("\n🛑 TelegrafPy stopped by user")
    except Exception as e:
        print(f"❌ Error running TelegrafPy: {e}")

def main():
    parser = argparse.ArgumentParser(description='TelegrafPy Quick Start')
    parser.add_argument('--config', '-c', default='config/telegraf_basic.toml',
                       help='Configuration file to use')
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
        check_dependencies()
        return

    # Check dependencies first
    if not check_dependencies():
        print("\n💡 Install missing dependencies and try again")
        return

    # Validate configuration
    if not validate_config(args.config):
        print("\n💡 Fix configuration errors and try again")
        return

    if args.validate_only:
        print("✅ Configuration is ready to use!")
        return

    # Run TelegrafPy
    print(f"\n🎯 Configuration: {args.config}")
    print("🔧 Starting TelegrafPy...")
    print("   Press Ctrl+C to stop")
    print()

    run_telegrafpy(args.config, args.dry_run)

if __name__ == "__main__":
    main()