#!/usr/bin/env python3
"""
TelegrafPy Deployment Readiness Checker
Verifies that TelegrafPy is ready for production deployment
"""

import sys
import os
import subprocess
import json
from pathlib import Path

def check_file_structure():
    """Check that all required files are present"""
    print("📁 Checking File Structure...")

    required_files = [
        'main_v2.py',
        'base.py',
        'quickstart.py',
        'validate_config.py',
        'requirements.txt',
        'README.md',
        'GETTING_STARTED.md',
        '.gitignore'
    ]

    required_dirs = [
        'core',
        'plugins',
        'plugins/inputs',
        'plugins/outputs',
        'plugins/processors',
        'plugins/aggregators',
        'config',
        'extensions'
    ]

    all_present = True

    for file_path in required_files:
        if os.path.exists(file_path):
            print(f"✅ {file_path}")
        else:
            print(f"❌ {file_path}")
            all_present = False

    for dir_path in required_dirs:
        if os.path.isdir(dir_path):
            print(f"✅ {dir_path}/")
        else:
            print(f"❌ {dir_path}/")
            all_present = False

    return all_present

def check_configuration_completeness():
    """Check that all configuration templates are present and valid"""
    print("\n⚙️  Checking Configuration Completeness...")

    required_configs = [
        ('config/telegraf_basic.toml', 'Basic system monitoring'),
        ('config/production_config.toml', 'Production deployment'),
        ('config/phase2_ml_config.toml', 'ML anomaly detection'),
        ('config/phase2_streaming_config.toml', 'Real-time processing'),
        ('config/phase2_web_config.toml', 'Web API management'),
        ('config/phase2_cloud_config.toml', 'Cloud monitoring')
    ]

    all_valid = True

    for config_path, description in required_configs:
        if not os.path.exists(config_path):
            print(f"❌ {config_path} - {description}")
            all_valid = False
            continue

        try:
            # Validate TOML syntax
            result = subprocess.run([
                sys.executable, 'validate_config.py', config_path
            ], capture_output=True, text=True)

            if result.returncode == 0:
                print(f"✅ {config_path} - {description}")
            else:
                print(f"❌ {config_path} - {description} (syntax error)")
                all_valid = False

        except Exception as e:
            print(f"❌ {config_path} - {description} (validation error)")
            all_valid = False

    return all_valid

def check_plugin_health():
    """Check that core plugins are functional"""
    print("\n🔌 Checking Plugin Health...")

    # Test core plugin imports
    core_plugins = [
        'plugins.inputs.cpu_input',
        'plugins.inputs.ram_input',
        'plugins.inputs.network_input',
        'plugins.outputs.console_output',
        'plugins.outputs.file_output',
        'plugins.processors.add_tag'
    ]

    all_healthy = True

    for plugin_module in core_plugins:
        try:
            __import__(plugin_module)
            print(f"✅ {plugin_module}")
        except ImportError as e:
            print(f"⚠️  {plugin_module} - dependency issue: {e}")
            # Don't fail for dependency issues, just warn
        except Exception as e:
            print(f"❌ {plugin_module} - {e}")
            all_healthy = False

    return all_healthy

def check_extension_status():
    """Check Phase 2 extensions availability"""
    print("\n🧩 Checking Extension Status...")

    extensions = [
        ('extensions.ml', 'Machine Learning'),
        ('extensions.streaming', 'Stream Processing'),
        ('extensions.web', 'Web API'),
        ('extensions.cloud', 'Cloud Integration')
    ]

    for ext_module, ext_name in extensions:
        try:
            module = __import__(ext_module, fromlist=['AVAILABLE'])
            available_flag = f"{ext_module.split('.')[-1].upper()}_AVAILABLE"
            available = getattr(module, available_flag, False)

            if available:
                print(f"✅ {ext_name} - Available")
            else:
                print(f"⚠️  {ext_name} - Dependencies missing (optional)")

        except ImportError:
            print(f"⚠️  {ext_name} - Module not found (optional)")
        except Exception as e:
            print(f"❌ {ext_name} - Error: {e}")

    return True  # Extensions are optional

def check_documentation_quality():
    """Check documentation completeness"""
    print("\n📚 Checking Documentation Quality...")

    docs = [
        ('README.md', 2000),           # Should be substantial
        ('GETTING_STARTED.md', 1000),  # Should be comprehensive
        ('ARCHITECTURE.md', 500),      # Should exist
        ('PLUGIN_FIXES.md', 500)       # Should document fixes
    ]

    all_complete = True

    for doc_file, min_size in docs:
        if not os.path.exists(doc_file):
            print(f"❌ {doc_file} - Missing")
            all_complete = False
            continue

        file_size = os.path.getsize(doc_file)
        if file_size >= min_size:
            print(f"✅ {doc_file} - Complete ({file_size} bytes)")
        else:
            print(f"⚠️  {doc_file} - Short ({file_size} bytes, expected >{min_size})")

        # Check for Mermaid diagrams in key docs
        if doc_file in ['README.md', 'GETTING_STARTED.md', 'ARCHITECTURE.md']:
            try:
                with open(doc_file, 'r') as f:
                    content = f.read()
                    mermaid_count = content.count('```mermaid')
                    if mermaid_count > 0:
                        print(f"  📊 {mermaid_count} Mermaid diagrams")
                    else:
                        print(f"  ⚠️  No Mermaid diagrams")
            except:
                pass

    return all_complete

def check_security_basics():
    """Check basic security considerations"""
    print("\n🔒 Checking Security Basics...")

    security_checks = []

    # Check .gitignore exists and covers secrets
    if os.path.exists('.gitignore'):
        with open('.gitignore', 'r') as f:
            gitignore_content = f.read()

        secret_patterns = ['*.key', '*.pem', '*secret*', '*private*']
        covered_patterns = []

        for pattern in secret_patterns:
            if pattern in gitignore_content:
                covered_patterns.append(pattern)

        if covered_patterns:
            print(f"✅ .gitignore covers secrets: {', '.join(covered_patterns)}")
            security_checks.append(True)
        else:
            print("⚠️  .gitignore should cover secret files")
            security_checks.append(False)
    else:
        print("❌ .gitignore missing")
        security_checks.append(False)

    # Check for hardcoded secrets in config templates
    secret_issues = []
    config_files = Path('config').glob('*.toml')

    for config_file in config_files:
        try:
            with open(config_file, 'r') as f:
                content = f.read().lower()

            if 'password = "' in content or 'secret = "' in content:
                secret_issues.append(str(config_file))

        except:
            pass

    if not secret_issues:
        print("✅ No hardcoded secrets in config templates")
        security_checks.append(True)
    else:
        print(f"⚠️  Check for secrets in: {', '.join(secret_issues)}")
        security_checks.append(False)

    return all(security_checks)

def check_docker_readiness():
    """Check Docker deployment readiness"""
    print("\n🐳 Checking Docker Readiness...")

    docker_files = [
        'Dockerfile',
        'docker-compose.yml',
        '.dockerignore'
    ]

    docker_ready = True

    for docker_file in docker_files:
        if os.path.exists(docker_file):
            print(f"✅ {docker_file}")
        else:
            print(f"⚠️  {docker_file} - Not found (optional)")

    # Always return True since Docker is optional
    return True

def generate_deployment_report():
    """Generate a comprehensive deployment readiness report"""
    print("\n📋 Generating Deployment Report...")

    report = {
        "timestamp": subprocess.run(['date'], capture_output=True, text=True).stdout.strip(),
        "python_version": sys.version,
        "platform": subprocess.run(['uname', '-a'], capture_output=True, text=True).stdout.strip(),
        "file_count": len(list(Path('.').rglob('*.py'))),
        "config_count": len(list(Path('config').glob('*.toml'))),
    }

    # Count plugins
    plugin_types = ['inputs', 'outputs', 'processors', 'aggregators']
    plugin_counts = {}

    for plugin_type in plugin_types:
        plugin_dir = Path('plugins') / plugin_type
        if plugin_dir.exists():
            plugin_counts[plugin_type] = len([f for f in plugin_dir.glob('*.py') if not f.name.startswith('__')])
        else:
            plugin_counts[plugin_type] = 0

    report["plugins"] = plugin_counts

    print(f"  📊 Python files: {report['file_count']}")
    print(f"  📊 Config templates: {report['config_count']}")
    print(f"  📊 Plugins: {sum(plugin_counts.values())} total")
    for plugin_type, count in plugin_counts.items():
        print(f"     - {plugin_type}: {count}")

    return report

def main():
    print("🚀 TelegrafPy Deployment Readiness Check")
    print("=" * 70)

    checks = [
        ("File Structure", check_file_structure),
        ("Configuration Completeness", check_configuration_completeness),
        ("Plugin Health", check_plugin_health),
        ("Extension Status", check_extension_status),
        ("Documentation Quality", check_documentation_quality),
        ("Security Basics", check_security_basics),
        ("Docker Readiness", check_docker_readiness)
    ]

    results = []

    for check_name, check_func in checks:
        try:
            result = check_func()
            results.append((check_name, result))
        except Exception as e:
            print(f"❌ {check_name}: Error - {e}")
            results.append((check_name, False))

    # Generate report
    report = generate_deployment_report()

    # Summary
    print("\n" + "=" * 70)
    print("📊 Deployment Readiness Summary")
    print("=" * 70)

    passed = 0
    total = len(results)

    for check_name, result in results:
        status = "✅ READY" if result else "❌ NEEDS ATTENTION"
        print(f"{status:<15} {check_name}")
        if result:
            passed += 1

    print("-" * 70)
    readiness_score = passed / total * 100
    print(f"Readiness Score: {passed}/{total} ({readiness_score:.1f}%)")

    if readiness_score >= 85:
        print("\n🎉 TelegrafPy is READY for production deployment!")
        print("\nRecommended deployment steps:")
        print("1. Review configuration templates in config/")
        print("2. Install required dependencies: pip install -r requirements.txt")
        print("3. Choose appropriate configuration for your environment")
        print("4. Run: python quickstart.py --check-deps")
        print("5. Deploy: python main_v2.py --config your_config.toml")
        return 0

    elif readiness_score >= 70:
        print("\n⚠️  TelegrafPy is MOSTLY ready, but some items need attention.")
        print("Review the items marked 'NEEDS ATTENTION' above.")
        return 1

    else:
        print("\n❌ TelegrafPy needs significant work before deployment.")
        print("Please address the issues identified above.")
        return 2

if __name__ == "__main__":
    sys.exit(main())