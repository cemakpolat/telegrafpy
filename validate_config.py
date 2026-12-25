#!/usr/bin/env python3
"""
Simple TOML configuration validator
"""

import sys
import os

def validate_toml_syntax(file_path):
    """Validate TOML syntax by attempting to parse it"""
    try:
        # Try using tomllib (Python 3.11+) or toml
        try:
            import tomllib
            with open(file_path, 'rb') as f:
                config = tomllib.load(f)
        except ImportError:
            try:
                import toml
                config = toml.load(file_path)
            except ImportError:
                print("❌ No TOML parser available (tomllib or toml package)")
                return False

        print("✅ TOML syntax is valid")
        print(f"📊 Found {len(config)} top-level sections:")
        for key in sorted(config.keys()):
            if isinstance(config[key], dict):
                subsections = len(config[key])
                print(f"   - {key}: {subsections} subsections")
            else:
                print(f"   - {key}: {type(config[key]).__name__}")

        return True

    except Exception as e:
        print(f"❌ TOML syntax error: {e}")
        return False

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python validate_config.py <config_file>")
        sys.exit(1)

    config_file = sys.argv[1]
    if not os.path.exists(config_file):
        print(f"❌ Config file not found: {config_file}")
        sys.exit(1)

    print(f"🔍 Validating {config_file}...")
    if validate_toml_syntax(config_file):
        print("🎉 Configuration is valid!")
        sys.exit(0)
    else:
        print("💥 Configuration has errors!")
        sys.exit(1)