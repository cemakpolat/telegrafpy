from setuptools import setup, find_packages

# Read requirements from requirements.txt
with open('requirements.txt') as f:
    requirements = [line.strip() for line in f if line.strip() and not line.startswith('#')]

# Read long description from README
with open('README.md', encoding='utf-8') as f:
    long_description = f.read()

setup(
    name="telegrafpy",
    version="1.0.0",
    description="A Telegraf-style metrics agent in Python with 50+ plugins for metrics collection, processing, and forwarding",
    long_description=long_description,
    long_description_content_type="text/markdown",
    author="Cem Akpolat",
    author_email="akpolatcem@gmail.com",
    url="https://github.com/cemakpolat/telegrafpy",
    packages=find_packages(exclude=['tests', 'tests.*', 'docs', 'examples']),
    install_requires=requirements,
    extras_require={
        'dev': [
            'pytest>=7.0.0',
            'pytest-cov>=4.0.0',
            'pytest-asyncio>=0.21.0',
            'flake8>=6.0.0',
            'black>=23.0.0',
            'mypy>=1.0.0',
        ],
        'cloud': [
            'boto3>=1.26.0',  # AWS S3
            'google-cloud-storage>=2.10.0',  # Google Cloud Storage
            'azure-storage-blob>=12.17.0',  # Azure Blob Storage
        ],
        'ml': [
            'scikit-learn>=1.3.0',
            'numpy>=1.24.0',
        ],
        'streaming': [
            'apache-flink>=1.17.0',
        ],
        'web': [
            'flask>=2.3.0',
            'flask-socketio>=5.3.0',
        ],
    },
    entry_points={
        'console_scripts': [
            'telegrafpy=main_v2:cli',
            'telegrafpy-quickstart=quickstart:main',
            'telegrafpy-validate=validate_config:main',
        ],
    },
    classifiers=[
        'Development Status :: 4 - Beta',
        'Intended Audience :: Developers',
        'Intended Audience :: System Administrators',
        'Topic :: System :: Monitoring',
        'Topic :: System :: Networking :: Monitoring',
        'License :: OSI Approved :: MIT License',
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.9',
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Operating System :: OS Independent',
    ],
    keywords='telegraf metrics monitoring observability iot timeseries influxdb prometheus',
    python_requires='>=3.9',
    project_urls={
        'Bug Reports': 'https://github.com/cemakpolat/telegrafpy/issues',
        'Source': 'https://github.com/cemakpolat/telegrafpy',
        'Documentation': 'https://github.com/cemakpolat/telegrafpy/blob/main/docs/GETTING_STARTED.md',
    },
    include_package_data=True,
    zip_safe=False,
)