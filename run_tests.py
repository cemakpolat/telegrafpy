#!/usr/bin/env python3
"""
TelegrafPy Test Runner
Runs comprehensive tests for all plugins with proper reporting
"""

import sys
import os
import subprocess
import time
from pathlib import Path

# Add project root to Python path
sys.path.insert(0, os.path.dirname(__file__))

def run_command(cmd, description):
    """Run a command and return success status"""
    print(f"\n{'='*60}")
    print(f"🧪 {description}")
    print(f"{'='*60}")
    print(f"Command: {' '.join(cmd)}")
    print()

    start_time = time.time()
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=os.path.dirname(__file__)
        )
        duration = time.time() - start_time

        if result.returncode == 0:
            print(f"✅ SUCCESS ({duration:.2f}s)")
            if result.stdout:
                print("\nOutput:")
                print(result.stdout)
        else:
            print(f"❌ FAILED ({duration:.2f}s)")
            if result.stdout:
                print("\nStdout:")
                print(result.stdout)
            if result.stderr:
                print("\nStderr:")
                print(result.stderr)

        return result.returncode == 0

    except Exception as e:
        print(f"❌ ERROR: {e}")
        return False

def check_requirements():
    """Check if required packages are installed"""
    print("🔍 Checking requirements...")

    required_packages = [
        'pytest', 'paho-mqtt', 'requests', 'toml'
    ]

    missing_packages = []
    for package in required_packages:
        try:
            __import__(package.replace('-', '_'))
            print(f"  ✅ {package}")
        except ImportError:
            print(f"  ❌ {package}")
            missing_packages.append(package)

    if missing_packages:
        print(f"\n⚠️  Missing packages: {', '.join(missing_packages)}")
        print("Install with: pip install " + " ".join(missing_packages))
        return False

    print("✅ All requirements satisfied")
    return True

def run_linting():
    """Run code linting if available"""
    print("\n🧹 Running code quality checks...")

    # Check if flake8 is available
    try:
        result = subprocess.run(['flake8', '--version'], capture_output=True)
        if result.returncode == 0:
            return run_command([
                'flake8',
                'plugins/',
                'tests/',
                '--max-line-length=120',
                '--ignore=E501,W503'
            ], "Linting code with flake8")
        else:
            print("⚠️  flake8 not available, skipping linting")
            return True
    except FileNotFoundError:
        print("⚠️  flake8 not found, skipping linting")
        return True

def run_unit_tests():
    """Run unit tests for all plugins"""
    test_commands = [
        # Input plugin tests
        (['python', '-m', 'pytest', 'tests/inputs/', '-v', '--tb=short'],
         "Input Plugin Tests"),

        # Output plugin tests
        (['python', '-m', 'pytest', 'tests/outputs/', '-v', '--tb=short'],
         "Output Plugin Tests"),

        # Processor plugin tests
        (['python', '-m', 'pytest', 'tests/processors/', '-v', '--tb=short'],
         "Processor Plugin Tests"),

        # All tests with coverage if available
        (['python', '-m', 'pytest', 'tests/', '-v', '--tb=short'],
         "All Plugin Tests"),
    ]

    results = []
    for cmd, description in test_commands:
        success = run_command(cmd, description)
        results.append((description, success))

    return results

def run_integration_tests():
    """Run integration tests"""
    print("\n🔗 Running Integration Tests...")

    # Test basic metric creation and processing
    integration_script = """
import sys
import os
sys.path.insert(0, '.')

from base import Metric
from plugins.processors.add_tag import Add_tagProcessor
from plugins.processors.python_code import Python_codeProcessor

# Test metric creation
metric = Metric("test", {"host": "localhost"}, {"value": 42})
print(f"✅ Metric created: {metric.name}")

# Test processor pipeline
tag_processor = Add_tagProcessor("environment", "test")
code_processor = Python_codeProcessor("metric.fields['doubled'] = metric.fields['value'] * 2")

# Process through pipeline
metrics = tag_processor.process([metric])
metrics = code_processor.process(metrics)

final_metric = metrics[0]
print(f"✅ Pipeline processed: {final_metric.tags['environment']}, doubled={final_metric.fields['doubled']}")

print("✅ Integration test passed")
"""

    try:
        result = subprocess.run(
            ['python', '-c', integration_script],
            capture_output=True,
            text=True,
            cwd=os.path.dirname(__file__)
        )

        if result.returncode == 0:
            print("✅ Integration test passed")
            print(result.stdout)
            return True
        else:
            print("❌ Integration test failed")
            print(result.stderr)
            return False

    except Exception as e:
        print(f"❌ Integration test error: {e}")
        return False

def run_syntax_check():
    """Check Python syntax for all files"""
    print("\n🔍 Checking Python syntax...")

    python_files = []
    for root, dirs, files in os.walk('.'):
        # Skip hidden directories and __pycache__
        dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']

        for file in files:
            if file.endswith('.py'):
                python_files.append(os.path.join(root, file))

    failed_files = []
    for file in python_files:
        try:
            with open(file, 'r') as f:
                compile(f.read(), file, 'exec')
            print(f"  ✅ {file}")
        except SyntaxError as e:
            print(f"  ❌ {file}: {e}")
            failed_files.append(file)
        except Exception as e:
            print(f"  ⚠️  {file}: {e}")

    if failed_files:
        print(f"\n❌ Syntax errors in {len(failed_files)} files")
        return False
    else:
        print(f"\n✅ All {len(python_files)} Python files have valid syntax")
        return True

def main():
    """Main test runner"""
    print("🚀 TelegrafPy Test Suite")
    print("=" * 60)

    start_time = time.time()
    all_passed = True

    # Check requirements
    if not check_requirements():
        print("❌ Requirements check failed")
        return 1

    # Syntax check
    if not run_syntax_check():
        print("❌ Syntax check failed")
        all_passed = False

    # Linting (optional)
    if not run_linting():
        print("⚠️  Linting issues found (not fatal)")

    # Unit tests
    test_results = run_unit_tests()
    for description, success in test_results:
        if not success:
            print(f"❌ {description} failed")
            all_passed = False

    # Integration tests
    if not run_integration_tests():
        print("❌ Integration tests failed")
        all_passed = False

    # Summary
    duration = time.time() - start_time
    print(f"\n{'='*60}")
    print("📊 TEST SUMMARY")
    print(f"{'='*60}")
    print(f"Duration: {duration:.2f}s")

    if all_passed:
        print("🎉 ALL TESTS PASSED!")
        print("\n✅ Your TelegrafPy communication is ready for device testing!")
        print("\nNext steps:")
        print("  1. Start device simulators: python tests/simulate_devices.py all")
        print("  2. Run TelegrafPy: python agent.py --config config/mqtt_http_example.toml")
        print("  3. Monitor metrics in your configured outputs")
        return 0
    else:
        print("❌ SOME TESTS FAILED!")
        print("\n🔧 Please fix the failing tests before proceeding")
        return 1

if __name__ == "__main__":
    sys.exit(main())