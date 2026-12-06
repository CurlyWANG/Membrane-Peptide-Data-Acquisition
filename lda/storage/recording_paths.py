"""Recording locations used by both the Data browser and the report exporter."""
import re


def pipette_number(folder):
    match = re.match(r"^P(?:ipette[-_ ]*)?(\d+)(?=\D|$)", folder.name, re.I)
    return int(match[1]) if match else None


def recording_paths(folder):
    directories = [folder]
    if pipette_number(folder) is not None:
        directories.append(folder / "Data")
    for directory in directories:
        if directory.is_dir():
            yield from (p for p in directory.iterdir() if not p.name.startswith(".")
                        and p.suffix.lower() == ".tdms" and p.is_file())
