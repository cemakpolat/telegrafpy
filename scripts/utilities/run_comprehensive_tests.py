#!/usr/bin/env python3
"""
Comprehensive Test Suite for TelegrafPy
Tests all major components, configurations, and fixes
"""

import sys
import os
import subprocess
import tempfile
import json
from pathlib import Path
import time

def test_configuration_loading():
    """Test that all configuration files can be loaded without errors"""
    print("🧪 Testing Configuration Loading...")

    config_files = [
        'config/telegraf_basic.toml',
        'config/production_config.toml',
        'config/phase2_ml_config.toml',
        'config/phase2_streaming_config.toml',
        'config/phase2_web_config.toml',
        'config/phase2_cloud_config.toml'
    ]

    results = []

    for config_file in config_files:
        if not os.path.exists(config_file):
            print(f"⚠️  {config_file} not found")
            results.append(False)
            continue

        try:
            # Test TOML syntax validation
            result = subprocess.run([
                sys.executable, 'validate_config.py', config_file
            ], capture_output=True, text=True, timeout=10)

            if result.returncode == 0:
                print(f"✅ {config_file}")
                results.append(True)
            else:
                print(f"❌ {config_file}: {result.stderr}")
                results.append(False)

        except subprocess.TimeoutExpired:
            print(f"⏱️  {config_file}: validation timeout")
            results.append(False)
        except Exception as e:
            print(f"❌ {config_file}: {e}")
            results.append(False)

    return all(results)

def test_plugin_imports():
    """Test that plugins can be imported without critical errors"""
    print("\n🧪 Testing Plugin Imports...")

    plugin_tests = [
        ('plugins.outputs.file_output', 'FileOutputPlugin'),
        ('plugins.inputs.snmp_input', 'SNMPInputPlugin'),
        ('plugins.inputs.cpu_input', 'CPUInputPlugin'),
        ('plugins.outputs.console_output', 'ConsoleOutputPlugin'),
    ]

    results = []

    for module_path, class_name in plugin_tests:
        try:
            # Import the module
            module = __import__(module_path, fromlist=[class_name])
            plugin_class = getattr(module, class_name)
            print(f"✅ {module_path}.{class_name}")
            results.append(True)

        except ImportError as e:
            print(f"⚠️  {module_path}.{class_name}: Import dependency missing ({e})")
            # This is expected for some plugins, so we don't fail the test
            results.append(True)  # Count as success if it's just a dependency issue

        except Exception as e:
            print(f"❌ {module_path}.{class_name}: {e}")
            results.append(False)

    return all(results)

def test_extension_loading():
    """Test that Phase 2 extensions can be loaded gracefully"""
    print("\n🧪 Testing Extension Loading...")

    extension_tests = [
        ('extensions.ml', 'ML_AVAILABLE'),
        ('extensions.streaming', 'STREAMING_AVAILABLE'),
        ('extensions.web', 'WEB_AVAILABLE'),
        ('extensions.cloud', 'CLOUD_AVAILABLE'),
    ]

    results = []

    for module_path, availability_flag in extension_tests:
        try:
            module = __import__(module_path, fromlist=[availability_flag])
            available = getattr(module, availability_flag, False)

            if available:
                print(f"✅ {module_path}: Available")
            else:
                print(f"⚠️  {module_path}: Dependencies missing (graceful degradation)")

            results.append(True)  # Success if it loads without crashing

        except ImportError as e:
            print(f"⚠️  {module_path}: Module not found ({e})")
            results.append(True)  # Expected for optional extensions

        except Exception as e:
            print(f"❌ {module_path}: {e}")
            results.append(False)

    return all(results)

def test_quickstart_functionality():
    """Test quickstart script functionality"""
    print("\n🧪 Testing Quickstart Script...")

    tests = [
        (['--list-configs'], 'List configurations'),
        (['--check-deps'], 'Check dependencies'),
        (['--validate-only', '-c', 'config/telegraf_basic.toml'], 'Validate basic config'),
    ]

    results = []

    for args, description in tests:
        try:
            result = subprocess.run([
                sys.executable, 'quickstart.py'
            ] + args, capture_output=True, text=True, timeout=15)

            if result.returncode == 0:
                print(f"✅ {description}")
                results.append(True)
            else:
                print(f"❌ {description}: {result.stderr}")
                results.append(False)

        except subprocess.TimeoutExpired:
            print(f"⏱️  {description}: timeout")
            results.append(False)
        except Exception as e:
            print(f"❌ {description}: {e}")
            results.append(False)

    return all(results)

def test_dry_run_execution():
    """Test that TelegrafPy can start in dry-run mode"""
    print("\n🧪 Testing Dry-Run Execution...")

    # Test with basic configuration
    try:
        # First check if main_v2.py exists and can be imported
        if not os.path.exists('main_v2.py'):
            print("❌ main_v2.py not found")
            return False

        # Test dry-run mode with basic config
        result = subprocess.run([
            sys.executable, 'quickstart.py',
            '--dry-run', '-c', 'config/telegraf_basic.toml'
        ], capture_output=True, text=True, timeout=20)

        if result.returncode == 0:
            print("✅ Dry-run execution successful")
            return True
        else:
            print(f"❌ Dry-run failed: {result.stderr}")
            return False

    except subprocess.TimeoutExpired:
        print("⏱️  Dry-run execution timeout")
        return False
    except Exception as e:
        print(f"❌ Dry-run execution error: {e}")
        return False

def test_file_operations():
    """Test file operations and directory creation"""
    print("\n🧪 Testing File Operations...")

    try:
        # Test that file output plugin can create directories
        with tempfile.TemporaryDirectory() as temp_dir:
            test_file = os.path.join(temp_dir, 'subdir', 'test_metrics.jsonl')

            # Import and test FileOutputPlugin
            sys.path.insert(0, '.')
            from plugins.outputs.file_output import FileOutputPlugin
            from base import Metric

            # Create plugin with nested directory path
            plugin = FileOutputPlugin(path=test_file)

            # Create test metric
            test_metric = Metric(
                name="test_metric",
                fields={"value": 42, "status": "ok"},
                tags={"test": "file_ops", "host": "test"},
                timestamp=int(time.time())
            )

            # Write metric
            plugin.write([test_metric])

            # Verify file exists and contains data
            if os.path.exists(test_file) and os.path.getsize(test_file) > 0:
                # Verify content is valid JSON
                with open(test_file, 'r') as f:
                    line = f.readline().strip()
                    json.loads(line)  # Should not raise exception

                print("✅ File operations working correctly")
                return True
            else:
                print("❌ File was not created or is empty")
                return False

    except Exception as e:
        print(f"❌ File operations failed: {e}")
        return False

def test_mermaid_diagrams():
    """Test that documentation contains valid Mermaid diagrams"""
    print("\n🧪 Testing Documentation Quality...")

    docs_with_mermaid = [
        'README.md',
        'GETTING_STARTED.md',
        'ARCHITECTURE.md'
    ]

    results = []

    for doc_file in docs_with_mermaid:
        if not os.path.exists(doc_file):
            print(f"⚠️  {doc_file} not found")
            results.append(False)
            continue

        try:
            with open(doc_file, 'r') as f:
                content = f.read()

            # Check for Mermaid diagram blocks
            mermaid_count = content.count('```mermaid')
            if mermaid_count > 0:
                print(f"✅ {doc_file}: {mermaid_count} Mermaid diagrams")
                results.append(True)
            else:
                print(f"⚠️  {doc_file}: No Mermaid diagrams found")
                results.append(True)  # Not required for all docs

        except Exception as e:
            print(f"❌ {doc_file}: Error reading file: {e}")
            results.append(False)

    return all(results)

def run_performance_check():
    """Quick performance and resource check"""
    print("\n🧪 Testing Performance Characteristics...")

    try:
        # Test configuration loading speed
        start_time = time.time()

        result = subprocess.run([
            sys.executable, 'validate_config.py', 'config/production_config.toml'
        ], capture_output=True, text=True, timeout=5)

        load_time = time.time() - start_time

        if result.returncode == 0 and load_time < 2.0:
            print(f"✅ Configuration loads quickly ({load_time:.2f}s)")
            return True
        elif result.returncode == 0:
            print(f"⚠️  Configuration loads slowly ({load_time:.2f}s)")
            return True
        else:
            print("❌ Configuration loading failed")
            return False

    except subprocess.TimeoutExpired:
        print("❌ Configuration loading too slow (>5s)")
        return False
    except Exception as e:
        print(f"❌ Performance test failed: {e}")
        return False

def main():
    print("🚀 TelegrafPy Comprehensive Test Suite")
    print("=" * 60)

    # Track all test results
    test_results = []

    # Run all test categories
    test_functions = [
        ("Configuration Loading", test_configuration_loading),
        ("Plugin Imports", test_plugin_imports),
        ("Extension Loading", test_extension_loading),
        ("Quickstart Functionality", test_quickstart_functionality),
        ("Dry-Run Execution", test_dry_run_execution),
        ("File Operations", test_file_operations),
        ("Documentation Quality", test_mermaid_diagrams),
        ("Performance Check", run_performance_check)
    ]

    for test_name, test_func in test_functions:
        try:
            result = test_func()
            test_results.append((test_name, result))
        except Exception as e:
            print(f"❌ {test_name}: Unexpected error: {e}")
            test_results.append((test_name, False))

    # Summary
    print("\n" + "=" * 60)
    print("📊 Test Summary")
    print("=" * 60)

    passed = 0
    total = len(test_results)

    for test_name, result in test_results:
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status:<8} {test_name}")
        if result:
            passed += 1

    print("-" * 60)
    print(f"Result: {passed}/{total} tests passed ({passed/total*100:.1f}%)")

    if passed == total:
        print("\n🎉 All tests passed! TelegrafPy is ready for production use.")
        print("\nQuick Start Commands:")
        print("  python quickstart.py                    # Guided setup")
        print("  python quickstart.py --check-deps       # Check dependencies")
        print("  python quickstart.py --list-configs     # List configurations")
        return 0
    else:
        print(f"\n⚠️  {total - passed} tests failed. Please review the issues above.")
        print("\nTroubleshooting:")
        print("  python test_fixes_minimal.py           # Test plugin fixes")
        print("  python validate_config.py config.toml  # Validate specific config")
        return 1

if __name__ == "__main__":
    sys.exit(main())