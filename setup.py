from __future__ import annotations

import sys
from pathlib import Path

from setuptools import find_packages, setup


ROOT = Path(__file__).parent.resolve()

# Ensure the vendored versioneer module (stored in apiwrapper/) is importable
sys.path.insert(0, str(ROOT / "apiwrapper"))
import versioneer  # type: ignore  # noqa: E402


def _read_long_description() -> str:
    readme = ROOT / "README.md"
    if readme.exists():
        return readme.read_text(encoding="utf-8")
    return "QikProp v3 As a Service API Wrapper Library and CLI tool."


setup(
    name="qikpropservice",
    version=versioneer.get_version(),
    cmdclass=versioneer.get_cmdclass(),
    description="API wrapper CLI and library for MolSSI QikProp as a Service",
    long_description=_read_long_description(),
    long_description_content_type="text/markdown",
    author="Levi Naden",
    author_email="lnaden@vt.edu",
    url="https://github.com/MolSSI/qikpropservice",
    license="MIT",
    package_dir={"": "apiwrapper"},
    packages=find_packages(where="apiwrapper"),
    include_package_data=True,
    install_requires=["requests", "click", "pydantic", "tqdm"],
    extras_require={
        "tests": [
            "pytest",
            "pytest-cov",
        ],
    },
    python_requires=">=3.8",
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Science/Research",
        "Programming Language :: Python :: 3",
    ],
    entry_points={
        "console_scripts": [
            "qikpropcli = qikpropservice:qpcli",
        ],
    },
    zip_safe=True,
)
