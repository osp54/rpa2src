"""Round-trip verification of converted projects with a Ren'Py SDK (DESIGN §5.9)."""

from rpa2src.verify.astdiff import Comparison, compare
from rpa2src.verify.run import FileResult, VerifyResult, read_manifest, verify_project
from rpa2src.verify.sdk import Sdk, cache_dir, download, find_cached, open_sdk, parse_version

__all__ = [
    "Comparison", "FileResult", "Sdk", "VerifyResult", "cache_dir", "compare", "download",
    "find_cached", "open_sdk", "parse_version", "read_manifest", "verify_project",
]
