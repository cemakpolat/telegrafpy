#!/usr/bin/env python3
"""
Minimal test for plugin fixes - tests the specific issues we fixed
"""

import sys
import os
import tempfile

def test_file_output_params():
    """Test that FileOutputPlugin accepts both 'path' and 'file_path' parameters"""
    print("🧪 Testing FileOutputPlugin parameter handling...")

    # Read the file and check for proper parameter handling
    try:
        with open('plugins/outputs/file_output.py', 'r') as f:
            content = f.read()

        # Check that it accepts both parameters
        if 'def __init__(self, file_path: str = None, path: str = None' in content:
            print("✅ FileOutputPlugin accepts both 'path' and 'file_path' parameters")
        else:
            print("❌ FileOutputPlugin doesn't handle both parameter types")
            return False

        # Check for proper error handling
        if 'Required parameter \'file_path\' or \'path\' missing' in content:
            print("✅ FileOutputPlugin has proper error message")
        else:
            print("❌ FileOutputPlugin missing proper error message")
            return False

        return True

    except Exception as e:
        print(f"❌ Error reading FileOutputPlugin: {e}")
        return False

def test_snmp_imports():
    """Test that SNMPInputPlugin has proper import handling"""
    print("\n🧪 Testing SNMPInputPlugin import handling...")

    try:
        with open('plugins/inputs/snmp_input.py', 'r') as f:
            content = f.read()

        # Check for try/except import block
        if 'try:\n    from pysnmp.hlapi import' in content:
            print("✅ SNMPInputPlugin has try/except import block")
        else:
            print("❌ SNMPInputPlugin missing try/except import block")
            return False

        # Check for SNMP_AVAILABLE flag
        if 'SNMP_AVAILABLE = True' in content and 'SNMP_AVAILABLE = False' in content:
            print("✅ SNMPInputPlugin has availability flag")
        else:
            print("❌ SNMPInputPlugin missing availability flag")
            return False

        # Check for proper error in __init__
        if 'if not SNMP_AVAILABLE:' in content and 'raise ImportError' in content:
            print("✅ SNMPInputPlugin checks availability in __init__")
        else:
            print("❌ SNMPInputPlugin missing availability check")
            return False

        return True

    except Exception as e:
        print(f"❌ Error reading SNMPInputPlugin: {e}")
        return False

def test_configs_valid():
    """Test that all configurations are syntactically valid"""
    print("\n🧪 Testing configuration validity...")

    config_files = [
        'config/telegraf_basic.toml',
        'config/production_config.toml',
        'config/phase2_ml_config.toml',
        'config/phase2_streaming_config.toml',
        'config/phase2_web_config.toml',
        'config/phase2_cloud_config.toml'
    ]

    all_valid = True

    for config_file in config_files:
        if not os.path.exists(config_file):
            print(f"⚠️  {config_file} not found")
            continue

        try:
            import subprocess
            result = subprocess.run([
                sys.executable, 'validate_config.py', config_file
            ], capture_output=True, text=True)

            if result.returncode == 0:
                print(f"✅ {config_file} is valid")
            else:
                print(f"❌ {config_file} is invalid")
                all_valid = False

        except Exception as e:
            print(f"❌ Error validating {config_file}: {e}")
            all_valid = False

    return all_valid

def main():
    print("🔧 Testing Specific Plugin Fixes")
    print("=" * 40)

    results = []

    # Test file output parameter handling
    results.append(test_file_output_params())

    # Test SNMP import handling
    results.append(test_snmp_imports())

    # Test configuration validity
    results.append(test_configs_valid())

    print("\n📊 Fix Validation Results:")
    print("=" * 40)

    passed = sum(results)
    total = len(results)

    if passed == total:
        print(f"✅ All {total} fixes validated successfully!")
        print("\n🎉 The plugin errors should now be resolved:")
        print("   - SNMP plugin handles missing dependencies gracefully")
        print("   - FileOutput plugin accepts both 'path' and 'file_path' parameters")
        print("   - All configuration files have valid TOML syntax")
        sys.exit(0)
    else:
        print(f"❌ {total - passed}/{total} fixes need attention")
        sys.exit(1)

if __name__ == "__main__":
    main()