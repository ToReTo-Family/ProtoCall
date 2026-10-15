"""Freeze the existing environment without editable-project constraint entries."""
from importlib.metadata import distributions

for package in sorted(distributions(), key=lambda item: item.metadata["Name"].lower()):
    name = package.metadata["Name"]
    if name.lower().replace("_", "-") != "protocall-project":
        print(f"{name}=={package.version}")
