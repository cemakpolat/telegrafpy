#!/usr/bin/env python3
"""
Real Dependency Analysis for TelegrafPy
Accurately identifies actual third-party dependencies vs local modules
"""

import sys
import os
import ast
import importlib.util
from pathlib import Path

def extract_imports_from_file(file_path):
    """Extract imports, distinguishing between from imports and direct imports"""
    imports = {'direct': set(), 'from': set()}

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        tree = ast.parse(content)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports['direct'].add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports['from'].add(node.module.split('.')[0])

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

def is_local_module(module_name, project_root='.'):
    """Check if a module is a local project module"""
    local_indicators = {
        'base', 'core', 'plugins', 'extensions', 'tests',
        # Specific plugin modules
        'cpu_input', 'ram_input', 'network_input', 'console_output', 'file_output',
        'mqtt_input', 'websocket_input', 'http_api_input', 'mqtt_output', 'http_output',
        'basicstats', 'histogram', 'counter', 'processors', 'inputs', 'routes',
        'anomaly_detection', 'windowed_aggregation', 'streaming', 'server', 'providers',
        'secret_manager'
    }

    if module_name in local_indicators:
        return True

    # Check if there's a corresponding .py file in the project
    possible_paths = [
        Path(project_root) / f"{module_name}.py",
        Path(project_root) / module_name / "__init__.py",
        Path(project_root) / "plugins" / "inputs" / f"{module_name}.py",
        Path(project_root) / "plugins" / "outputs" / f"{module_name}.py",
        Path(project_root) / "plugins" / "processors" / f"{module_name}.py",
        Path(project_root) / "plugins" / "aggregators" / f"{module_name}.py",
        Path(project_root) / "extensions" / module_name / "__init__.py",
        Path(project_root) / "core" / f"{module_name}.py",
    ]

    return any(path.exists() for path in possible_paths)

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
        'tomllib', 'zoneinfo', 'graphlib', 'importlib', 'ast',
        'concurrent', 'signal', 'shlex', 'filter', 'cryptography'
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
    print("🔍 TelegrafPy Real Dependency Analysis")
    print("=" * 50)

    # Get project files only
    project_files = []
    exclude_patterns = {'.venv', 'venv', 'env', '__pycache__', '.git', 'site-packages'}

    for py_file in Path('.').rglob('*.py'):
        if any(pattern in str(py_file) for pattern in exclude_patterns):
            continue
        project_files.append(py_file)

    print(f"📊 Scanning {len(project_files)} project files")

    # Extract all imports
    all_direct_imports = set()
    all_from_imports = set()
    file_imports = {}

    for py_file in project_files:
        imports = extract_imports_from_file(py_file)
        file_imports[str(py_file)] = imports
        all_direct_imports.update(imports['direct'])
        all_from_imports.update(imports['from'])

    all_imports = all_direct_imports.union(all_from_imports)

    # Categorize imports accurately
    stdlib_modules = get_standard_library_modules()

    real_third_party = set()
    local_modules = set()
    standard_library = set()

    for imp in all_imports:
        if imp in stdlib_modules:
            standard_library.add(imp)
        elif is_local_module(imp):
            local_modules.add(imp)
        else:
            real_third_party.add(imp)

    print(f"\n📊 Accurate Import Categories:")
    print(f"  Standard Library: {len(standard_library)}")
    print(f"  Local modules: {len(local_modules)}")
    print(f"  Real third-party: {len(real_third_party)}")

    # Check requirements.txt
    requirements = check_requirements_file()

    # Package name mappings for common imports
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

    # Analyze real third-party dependencies
    print(f"\n🔍 Real Third-Party Dependencies:")

    available_deps = set()
    missing_deps = set()

    for dep in sorted(real_third_party):
        is_available = check_library_availability(dep)

        if is_available:
            available_deps.add(dep)
            print(f"✅ {dep}")
        else:
            missing_deps.add(dep)
            print(f"❌ {dep}")

    # Show files that use missing dependencies
    if missing_deps:
        print(f"\n🔧 Files using missing real dependencies:")
        for file_path, imports in file_imports.items():
            all_file_imports = imports['direct'].union(imports['from'])
            file_missing = all_file_imports.intersection(missing_deps)
            if file_missing:
                print(f"  📁 {file_path}")
                for dep in sorted(file_missing):
                    print(f"     ❌ {dep}")

    # Generate installation command
    if missing_deps:
        install_packages = []
        for dep in missing_deps:
            mapped = package_mapping.get(dep, dep)
            install_packages.append(mapped)

        print(f"\n💡 Installation command for missing dependencies:")
        print(f"pip install {' '.join(sorted(install_packages))}")

    # Check what's in requirements but not needed
    requirements_not_used = requirements - real_third_party
    if requirements_not_used:
        print(f"\n📋 In requirements.txt but not found in code:")
        for dep in sorted(requirements_not_used):
            print(f"  📦 {dep}")

    # Show complete analysis
    print(f"\n📦 Complete Real Third-Party Dependencies:")
    for dep in sorted(real_third_party):
        status = "✅" if dep in available_deps else "❌"
        mapped = package_mapping.get(dep, dep)
        in_req = "📋" if (dep in requirements or mapped in requirements) else "  "
        if mapped != dep:
            print(f"  {status} {in_req} {dep} ({mapped})")
        else:
            print(f"  {status} {in_req} {dep}")

    print(f"\n📦 Local Project Modules Found:")
    for mod in sorted(local_modules):
        print(f"  🏠 {mod}")

    # Summary
    print("\n" + "=" * 50)
    print("📋 SUMMARY")
    print("=" * 50)

    total_third_party = len(real_third_party)
    available_count = len(available_deps)
    missing_count = len(missing_deps)

    print(f"Project files analyzed: {len(project_files)}")
    print(f"Total imports found: {len(all_imports)}")
    print(f"Real third-party dependencies: {total_third_party}")
    print(f"Available: {available_count}")
    print(f"Missing: {missing_count}")

    if total_third_party > 0:
        availability_pct = available_count / total_third_party * 100
        print(f"Dependency availability: {availability_pct:.1f}%")

    if missing_count == 0:
        print("\n🎉 All real third-party dependencies are available!")
        return 0
    elif missing_count <= 5:
        print(f"\n⚠️  {missing_count} dependencies missing - manageable")
        return 1
    else:
        print(f"\n❌ {missing_count} dependencies missing - needs attention")
        return 2

if __name__ == "__main__":
    sys.exit(main())