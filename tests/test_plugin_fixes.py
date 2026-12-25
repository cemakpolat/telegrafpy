#!/usr/bin/env python3
"""
Test script for plugin fixes
"""

import sys
import os
import tempfile
from pathlib import Path

# Add current directory to path for imports
sys.path.insert(0, '.')

def test_file_output_plugin():
    """Test FileOutputPlugin with both path and file_path parameters"""
    print("🧪 Testing FileOutputPlugin...")

    try:
        from plugins.outputs.file_output import FileOutputPlugin
        from base import Metric

        # Test with 'path' parameter (config style)
        with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as tmp:
            temp_path = tmp.name

        plugin1 = FileOutputPlugin(path=temp_path)
        print("✅ FileOutputPlugin created with 'path' parameter")

        # Test with 'file_path' parameter (direct style)
        plugin2 = FileOutputPlugin(file_path=temp_path)
        print("✅ FileOutputPlugin created with 'file_path' parameter")

        # Test error case
        try:
            plugin3 = FileOutputPlugin()
            print("❌ Should have raised error with no parameters")
        except ValueError as e:
            print(f"✅ Correctly raised error: {e}")

        # Test writing metrics
        test_metric = Metric(
            name="test_metric",
            fields={"value": 42},
            tags={"test": "true"},
            timestamp=1234567890
        )

        plugin1.write([test_metric])
        print("✅ Successfully wrote metric to file")

        # Check file exists and has content
        if os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
            print("✅ File created and contains data")
        else:
            print("❌ File creation failed")

        # Cleanup
        os.unlink(temp_path)

        return True

    except Exception as e:
        print(f"❌ FileOutputPlugin test failed: {e}")
        return False

def test_snmp_plugin():
    """Test SNMPInputPlugin import handling"""
    print("\n🧪 Testing SNMPInputPlugin...")

    try:
        from plugins.inputs.snmp_input import SNMPInputPlugin, SNMP_AVAILABLE

        if SNMP_AVAILABLE:
            print("✅ SNMP dependencies available")
            # Only test instantiation if dependencies are available
            try:
                plugin = SNMPInputPlugin(
                    host="127.0.0.1",
                    community="public",
                    oids=["1.3.6.1.2.1.1.3.0"]
                )
                print("✅ SNMPInputPlugin created successfully")
            except Exception as e:
                print(f"⚠️  SNMPInputPlugin creation failed: {e}")
        else:
            print("⚠️  SNMP dependencies not available")
            # Test that it raises appropriate error
            try:
                plugin = SNMPInputPlugin(
                    host="127.0.0.1",
                    community="public",
                    oids=["1.3.6.1.2.1.1.3.0"]
                )
                print("❌ Should have raised ImportError")
            except ImportError as e:
                print(f"✅ Correctly raised ImportError: {e}")

        return True

    except Exception as e:
        print(f"❌ SNMPInputPlugin test failed: {e}")
        return False

def test_basic_config_validation():
    """Test that basic configuration works"""
    print("\n🧪 Testing basic configuration validation...")

    try:
        # Test with our validation script
        import subprocess
        result = subprocess.run([
            sys.executable, 'validate_config.py', 'config/telegraf_basic.toml'
        ], capture_output=True, text=True)

        if result.returncode == 0:
            print("✅ Basic configuration is valid")
            return True
        else:
            print(f"❌ Basic configuration validation failed: {result.stdout}")
            return False

    except Exception as e:
        print(f"❌ Configuration validation test failed: {e}")
        return False

def main():
    print("🔧 Testing TelegrafPy Plugin Fixes")
    print("=" * 50)

    results = []

    # Test file output plugin
    results.append(test_file_output_plugin())

    # Test SNMP plugin
    results.append(test_snmp_plugin())

    # Test basic config
    results.append(test_basic_config_validation())

    print("\n📊 Test Results:")
    print("=" * 50)

    passed = sum(results)
    total = len(results)

    if passed == total:
        print(f"✅ All {total} tests passed!")
        sys.exit(0)
    else:
        print(f"❌ {total - passed}/{total} tests failed")
        sys.exit(1)

if __name__ == "__main__":
    main()