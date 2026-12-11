"""FC Online Manager Assistant for Windows."""

__version__ = "4.0.0"

# Release sequence is 4.0.0, 4.0.1 through 4.0.9, then 4.1.0.
# Keep three components in packages so existing automatic updaters can read them.
def display_version(version):
    parts = version.split(".")
    if len(parts) == 3 and parts[2] == "0":
        return ".".join(parts[:2])
    return version
