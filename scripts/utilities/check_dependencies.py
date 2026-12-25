#!/usr/bin/env python3
"""
Comprehensive Dependency Checker for TelegrafPy
Scans all Python files and identifies missing libraries
"""

import sys
import os
import ast
import subprocess
from pathlib import Path
from collections import defaultdict
import importlib.util

def extract_imports_from_file(file_path):
    """Extract all import statements from a Python file"""
    imports = set()

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Parse the AST
        tree = ast.parse(content)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module.split('.')[0])

    except Exception as e:
        print(f"⚠️  Error parsing {file_path}: {e}")

    return imports

def check_library_availability(library_name):
    """Check if a library is available in the current environment"""
    try:
        spec = importlib.util.find_spec(library_name)
        return spec is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False

def get_standard_library_modules():
    """Get a set of standard library module names"""
    # Common standard library modules
    stdlib_modules = {
        'sys', 'os', 'json', 'time', 'datetime', 'logging', 'threading',
        'asyncio', 'subprocess', 'pathlib', 'collections', 'itertools',
        'functools', 'typing', 'dataclasses', 'enum', 'abc', 're',
        'socket', 'urllib', 'http', 'ssl', 'hashlib', 'base64',
        'tempfile', 'shutil', 'glob', 'fnmatch', 'stat', 'platform',
        'argparse', 'configparser', 'io', 'csv', 'xml', 'html',
        'unittest', 'doctest', 'pickle', 'gzip', 'zipfile', 'tarfile',
        'email', 'calendar', 'random', 'math', 'statistics', 'decimal',
        'fractions', 'sqlite3', 'dbm', 'uuid', 'queue', 'heapq',
        'bisect', 'weakref', 'copy', 'struct', 'codecs', 'locale',
        'gettext', 'string', 'textwrap', 'unicodedata', 'stringprep',
        'readline', 'rlcompleter', 'pprint', 'reprlib', 'warnings',
        'contextlib', 'atexit', 'traceback', 'gc', 'inspect', 'site'
    }
    return stdlib_modules

def categorize_imports(all_imports):
    """Categorize imports into standard library, third-party, and local"""
    stdlib_modules = get_standard_library_modules()

    categorized = {
        'standard_library': set(),
        'third_party': set(),
        'local': set(),
        'unknown': set()
    }

    for imp in all_imports:
        if imp in stdlib_modules:
            categorized['standard_library'].add(imp)
        elif imp in ['base', 'core', 'plugins', 'extensions']:
            categorized['local'].add(imp)
        elif imp.startswith('_'):
            categorized['local'].add(imp)
        else:
            categorized['third_party'].add(imp)

    return categorized

def scan_all_python_files():
    """Scan all Python files in the project"""
    print("🔍 Scanning all Python files for imports...")

    python_files = []
    all_imports = set()
    file_imports = {}

    # Find all Python files
    for py_file in Path('.').rglob('*.py'):
        if '__pycache__' in str(py_file):
            continue

        python_files.append(py_file)
        imports = extract_imports_from_file(py_file)
        file_imports[str(py_file)] = imports
        all_imports.update(imports)

    print(f"📊 Found {len(python_files)} Python files")
    print(f"📊 Found {len(all_imports)} unique imports")

    return python_files, all_imports, file_imports

def check_requirements_file():
    """Check what's in requirements.txt"""
    requirements = set()

    if os.path.exists('requirements.txt'):
        try:
            with open('requirements.txt', 'r') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#'):
                        # Extract package name (before >=, ==, etc.)
                        package = line.split('>=')[0].split('==')[0].split('<=')[0].split('>')[0].split('<')[0]
                        requirements.add(package.strip())
        except Exception as e:
            print(f"⚠️  Error reading requirements.txt: {e}")

    return requirements

def check_missing_dependencies(third_party_imports, requirements):
    """Check which third-party imports are missing from requirements.txt"""
    print("\n🔍 Checking dependency availability...")

    # Map common import names to package names
    package_mapping = {
        'sklearn': 'scikit-learn',
        'cv2': 'opencv-python',
        'PIL': 'Pillow',
        'yaml': 'PyYAML',
        'bs4': 'beautifulsoup4',
        'dateutil': 'python-dateutil',
        'serial': 'pyserial',
        'concurrent': 'futures',  # Built into Python 3+
        'tomllib': None,  # Built into Python 3.11+
        'paho': 'paho-mqtt',
    }

    missing_from_requirements = set()
    missing_from_system = set()
    available_imports = set()

    for imp in third_party_imports:
        # Check if available in system
        is_available = check_library_availability(imp)

        if is_available:
            available_imports.add(imp)
            print(f"✅ {imp}")
        else:
            missing_from_system.add(imp)
            print(f"❌ {imp} - Not available")

        # Check if in requirements.txt
        mapped_name = package_mapping.get(imp, imp)
        if mapped_name and mapped_name not in requirements and imp not in requirements:
            missing_from_requirements.add(imp)

    return missing_from_system, missing_from_requirements, available_imports

def analyze_file_specific_dependencies(file_imports, missing_from_system):
    """Analyze which files use missing dependencies"""
    print("\n📁 Analyzing file-specific dependencies...")

    problematic_files = {}

    for file_path, imports in file_imports.items():
        file_missing = imports.intersection(missing_from_system)
        if file_missing:
            problematic_files[file_path] = file_missing

    return problematic_files

def suggest_installation_commands(missing_deps):
    """Suggest pip install commands for missing dependencies"""
    if not missing_deps:
        return []

    # Common package mappings
    install_mapping = {
        'sklearn': 'scikit-learn',
        'cv2': 'opencv-python',
        'PIL': 'Pillow',
        'yaml': 'PyYAML',
        'bs4': 'beautifulsoup4',
        'dateutil': 'python-dateutil',
        'serial': 'pyserial',
        'paho': 'paho-mqtt',
    }

    install_packages = []
    for dep in missing_deps:
        package_name = install_mapping.get(dep, dep)
        if package_name:
            install_packages.append(package_name)

    return install_packages

def generate_comprehensive_requirements():
    """Generate a comprehensive requirements.txt based on actual usage"""
    print("\n📝 Generating comprehensive requirements...")

    # Known good versions for stability
    recommended_versions = {
        'toml': '>=0.10.2',
        'psutil': '>=5.8.0',
        'requests': '>=2.25.0',
        'fastapi': '>=0.100.0',
        'uvicorn': '>=0.20.0',
        'boto3': '>=1.26.0',
        'botocore': '>=1.29.0',
        'numpy': '>=1.21.0',
        'scikit-learn': '>=1.0.0',
        'paho-mqtt': '>=1.6.0',
        'pysnmp': '>=4.4.12',
        'influxdb': '>=5.3.1',
        'elasticsearch': '>=7.0.0',
        'redis': '>=4.0.0',
        'prometheus-client': '>=0.15.0',
        'docker': '>=6.0.0',
        'kubernetes': '>=25.0.0',
        'cryptography': '>=3.4.8',
        'watchdog': '>=3.0.0',
        'websockets': '>=10.0',
        'kafka-python': '>=3.0.13',
        'pika': '>=1.2.0',
        'aiocoap': '>=0.4.5',
        'hvac': '>=1.0.0',
    }

    return recommended_versions

def main():
    print("🔍 TelegrafPy Comprehensive Dependency Check")
    print("=" * 60)

    # Scan all files
    python_files, all_imports, file_imports = scan_all_python_files()

    # Categorize imports
    categorized = categorize_imports(all_imports)

    print(f"\n📊 Import Categories:")
    print(f"  Standard Library: {len(categorized['standard_library'])}")
    print(f"  Third-party: {len(categorized['third_party'])}")
    print(f"  Local modules: {len(categorized['local'])}")

    # Check requirements.txt
    requirements = check_requirements_file()
    print(f"\n📋 Requirements.txt contains {len(requirements)} packages")

    # Check missing dependencies
    missing_from_system, missing_from_requirements, available_imports = check_missing_dependencies(
        categorized['third_party'], requirements
    )

    # Analyze problematic files
    problematic_files = analyze_file_specific_dependencies(file_imports, missing_from_system)

    # Print detailed results
    print("\n" + "=" * 60)
    print("📊 DEPENDENCY ANALYSIS RESULTS")
    print("=" * 60)

    print(f"\n✅ Available Dependencies ({len(available_imports)}):")
    for dep in sorted(available_imports):
        print(f"  ✅ {dep}")

    if missing_from_system:
        print(f"\n❌ Missing Dependencies ({len(missing_from_system)}):")
        for dep in sorted(missing_from_system):
            print(f"  ❌ {dep}")

    if missing_from_requirements:
        print(f"\n⚠️  Not in requirements.txt ({len(missing_from_requirements)}):")
        for dep in sorted(missing_from_requirements):
            print(f"  ⚠️  {dep}")

    if problematic_files:
        print(f"\n🔧 Files with missing dependencies:")
        for file_path, missing_deps in problematic_files.items():
            print(f"  📁 {file_path}")
            for dep in sorted(missing_deps):
                print(f"     ❌ {dep}")

    # Suggest installation commands
    if missing_from_system:
        install_packages = suggest_installation_commands(missing_from_system)
        if install_packages:
            print(f"\n💡 Suggested installation commands:")
            print(f"pip install {' '.join(install_packages)}")

    # Generate comprehensive requirements
    recommended_versions = generate_comprehensive_requirements()

    print(f"\n📝 Recommended requirements.txt additions:")
    for package, version in recommended_versions.items():
        if package in missing_from_system or package in missing_from_requirements:
            print(f"  {package}{version}")

    # Summary
    print("\n" + "=" * 60)
    print("📋 SUMMARY")
    print("=" * 60)

    total_third_party = len(categorized['third_party'])
    available_count = len(available_imports)
    missing_count = len(missing_from_system)

    print(f"Third-party dependencies: {total_third_party}")
    print(f"Available: {available_count}")
    print(f"Missing: {missing_count}")
    print(f"Availability: {available_count/total_third_party*100:.1f}%" if total_third_party > 0 else "N/A")

    if missing_count == 0:
        print("\n🎉 All dependencies are available!")
        return 0
    elif missing_count <= 3:
        print(f"\n⚠️  {missing_count} dependencies missing - minor issues")
        return 1
    else:
        print(f"\n❌ {missing_count} dependencies missing - needs attention")
        return 2

if __name__ == "__main__":
    sys.exit(main())