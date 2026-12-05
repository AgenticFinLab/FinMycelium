import io
import os
import re

import setuptools


def get_long_description():
    base_dir = os.path.abspath(os.path.dirname(__file__))
    with io.open(os.path.join(base_dir, "description.txt"), encoding="utf-8") as f:
        return f.read()


def get_requirements():
    from pathlib import Path

    root = Path(__file__).resolve().parent
    requirements = []
    for line in (root / "requirements.txt").read_text().splitlines():
        if line.startswith("-r "):
            included = (root / line[3:].strip()).read_text().splitlines()
            requirements.extend(item for item in included if item and not item.startswith("#"))
        elif line and not line.startswith("#"):
            requirements.append(line)
    return requirements


def get_version():
    current_dir = os.path.abspath(os.path.dirname(__file__))
    version_file = os.path.join(current_dir, "finmy", "__init__.py")
    with io.open(version_file, encoding="utf-8") as f:
        return re.search(r'^__version__ = [\'"]([^\'"]*)[\'"]', f.read(), re.M).group(1)


setuptools.setup(
    name="finmy",
    version=get_version(),
    author="",
    license="Apache-2.0",
    description="Package for collecting financial data from various sources",
    long_description=get_long_description(),
    long_description_content_type="text/markdown",
    url="https://github.com/AgenticFinLab/FinMycelium",
    packages=setuptools.find_packages(exclude=["tests"]) + ["finmy.workbench.review_assets"],
    package_dir={"finmy.workbench.review_assets": "skills/review-person-epg/assets"},
    python_requires=">=3.11",
    install_requires=get_requirements(),
    extras_require={"tests": ["pytest"]},
    include_package_data=True,
    package_data={
        "configs": ["*.yml", "uTEST/builder/*.yml"],
        "finmy.workbench": ["style.css"],
        "finmy.workbench.review_assets": ["review-template.md"],
        "finmy.person_epg": ["schema.json", "schema_model.json", "gantt.html"],
        "finmy.person_epg.event": ["graph.html", "graph_authored.html", "graph_inspector.js"],
    },
    options={"bdist_wheel": {"python_tag": "py311"}},
    classifiers=[
        "Development Status :: 3 - Alpha",
        "License :: OSI Approved :: Apache Software License",
        "Operating System :: OS Independent",
        "Intended Audience :: Developers",
        "Intended Audience :: Science/Research",
        "Programming Language :: Python :: 3.11",
        "Topic :: Software Development :: Libraries",
        "Topic :: Software Development :: Libraries :: Python Modules",
        "Topic :: Education",
        "Topic :: Scientific/Engineering",
        "Topic :: Scientific/Engineering :: Artificial Intelligence",
    ],
    keywords="Data Spider, Financial Data, Large Language Models",
)
