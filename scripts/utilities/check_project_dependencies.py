#!/usr/bin/env python3
"""
Project-Specific Dependency Checker for TelegrafPy
Only scans actual project files, not virtual environment
"""

import sys
import os
import ast
import importlib.util
from pathlib import Path
from collections import defaultdict

def extract_imports_from_file(file_path):
    """Extract all import statements from a Python file"""
    imports = set()

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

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
    """Check if a library is available"""
    try:
        spec = importlib.util.find_spec(library_name)
        return spec is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False

def get_project_files():
    """Get only project Python files, excluding virtual environments and site-packages"""
    project_files = []
    exclude_patterns = {
        '.venv', 'venv', 'env', '__pycache__', '.git',
        'site-packages', 'dist-packages', 'build', 'dist'
    }

    for py_file in Path('.').rglob('*.py'):
        # Skip if any part of the path contains excluded patterns
        if any(pattern in str(py_file) for pattern in exclude_patterns):
            continue
        project_files.append(py_file)

    return project_files

def get_standard_library_modules():
    """Get standard library modules"""
    return {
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
        'contextlib', 'atexit', 'traceback', 'gc', 'inspect', 'site',
        'tomllib', 'zoneinfo', 'graphlib', 'importlib'
    }

def check_requirements_file():
    """Parse requirements.txt"""
    requirements = set()

    if os.path.exists('requirements.txt'):
        try:
            with open('requirements.txt', 'r') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#'):
                        # Extract package name
                        package = line.split('>=')[0].split('==')[0].split('<=')[0].split('>')[0].split('<')[0]
                        requirements.add(package.strip())
        except Exception as e:
            print(f"⚠️  Error reading requirements.txt: {e}")

    return requirements

def main():
    print("🔍 TelegrafPy Project Dependency Check")
    print("=" * 50)

    # Get project files only
    project_files = get_project_files()
    print(f"📊 Found {len(project_files)} project Python files")

    # Extract all imports from project files
    all_imports = set()
    file_imports = {}

    for py_file in project_files:
        imports = extract_imports_from_file(py_file)
        file_imports[str(py_file)] = imports
        all_imports.update(imports)

    print(f"📊 Found {len(all_imports)} unique imports in project")

    # Categorize imports
    stdlib_modules = get_standard_library_modules()
    local_modules = {'base', 'core', 'plugins', 'extensions'}

    standard_library = set()
    third_party = set()
    local = set()

    for imp in all_imports:
        if imp in stdlib_modules:
            standard_library.add(imp)
        elif imp in local_modules or imp.startswith('_'):
            local.add(imp)
        else:
            third_party.add(imp)

    print(f"\n📊 Import Categories:")
    print(f"  Standard Library: {len(standard_library)}")
    print(f"  Third-party: {len(third_party)}")
    print(f"  Local modules: {len(local)}")

    # Check requirements.txt
    requirements = check_requirements_file()
    print(f"  Requirements.txt: {len(requirements)} packages")

    # Analyze third-party dependencies
    print(f"\n🔍 Checking third-party dependencies:")

    missing_from_system = set()
    available_deps = set()
    missing_from_requirements = set()

    # Package name mappings
    package_mapping = {
        'sklearn': 'scikit-learn',
        'cv2': 'opencv-python',
        'PIL': 'Pillow',
        'yaml': 'PyYAML',
        'bs4': 'beautifulsoup4',
        'dateutil': 'python-dateutil',
        'serial': 'pyserial',
        'paho': 'paho-mqtt',
    }

    for dep in sorted(third_party):
        is_available = check_library_availability(dep)

        if is_available:
            available_deps.add(dep)
            print(f"✅ {dep}")
        else:
            missing_from_system.add(dep)
            print(f"❌ {dep}")

        # Check if in requirements.txt
        mapped_name = package_mapping.get(dep, dep)
        if mapped_name not in requirements and dep not in requirements:
            missing_from_requirements.add(dep)

    # Show files that use missing dependencies
    if missing_from_system:
        print(f"\n🔧 Files using missing dependencies:")
        for file_path, imports in file_imports.items():
            file_missing = imports.intersection(missing_from_system)
            if file_missing:
                print(f"  📁 {file_path}")
                for dep in sorted(file_missing):
                    print(f"     ❌ {dep}")

    # Suggest installation commands
    if missing_from_system:
        install_packages = []
        for dep in missing_from_system:
            mapped = package_mapping.get(dep, dep)
            install_packages.append(mapped)

        print(f"\n💡 Installation command:")
        print(f"pip install {' '.join(sorted(install_packages))}")

    # Check what's missing from requirements.txt
    if missing_from_requirements:
        print(f"\n⚠️  Missing from requirements.txt:")
        for dep in sorted(missing_from_requirements):
            mapped = package_mapping.get(dep, dep)
            print(f"  {mapped}")

    # Summary
    print("\n" + "=" * 50)
    print("📋 SUMMARY")
    print("=" * 50)

    total_third_party = len(third_party)
    available_count = len(available_deps)
    missing_count = len(missing_from_system)

    print(f"Project files scanned: {len(project_files)}")
    print(f"Third-party dependencies: {total_third_party}")
    print(f"Available: {available_count}")
    print(f"Missing: {missing_count}")

    if total_third_party > 0:
        availability_pct = available_count / total_third_party * 100
        print(f"Availability: {availability_pct:.1f}%")

    # Show specific third-party dependencies found
    print(f"\n📦 Third-party dependencies used in project:")
    for dep in sorted(third_party):
        status = "✅" if dep in available_deps else "❌"
        mapped = package_mapping.get(dep, dep)
        if mapped != dep:
            print(f"  {status} {dep} ({mapped})")
        else:
            print(f"  {status} {dep}")

    if missing_count == 0:
        print("\n🎉 All third-party dependencies are available!")
        return 0
    elif missing_count <= 3:
        print(f"\n⚠️  {missing_count} dependencies missing - minor issues")
        return 1
    else:
        print(f"\n❌ {missing_count} dependencies missing - needs attention")
        return 2

if __name__ == "__main__":
    sys.exit(main())