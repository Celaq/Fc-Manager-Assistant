"""FC Online Manager Assistant for Windows."""

__version__ = "3.4.0"

# Release sequence is 3.4.0, 3.4.1 through 3.4.9, then 3.5.0.
# Keep three components in packages so existing automatic updaters can read them.
def display_version(version):
    parts = version.split(".")
    if len(parts) == 3 and parts[2] == "0":
        return ".".join(parts[:2])
    return version
