"""Readiness check for the Index page module graph.

The updater and server control scripts call this after a restart. It loads the
entry module over HTTP and follows every relative import, so a server still
serving routes from an older release fails the check instead of returning a
page whose nested bootstrap modules cannot load.
"""

import argparse
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

INDEX_ENTRY_PATH = "/templates/index/index.js"
IMPORT_PATTERN = re.compile(r"""(?:from|import)\s*(?:\(\s*)?["'](\.{1,2}/[^"']+)["']""")
MAX_INDEX_MODULES = 200


class IndexReadinessError(RuntimeError):
    """Raised when the entry module or one of its imports cannot be loaded."""


def relative_imports(source: str) -> list[str]:
    """Return the relative module specifiers imported by an ES module."""
    return IMPORT_PATTERN.findall(source)


def resolve_module_path(current_path: str, specifier: str) -> str:
    """Resolve a relative import against its module URL and drop the query."""
    base = f"http://index-readiness.invalid{current_path}"
    return urllib.parse.urlsplit(urllib.parse.urljoin(base, specifier)).path


def check_index_modules(
    fetch: Callable[[str], str],
    entry: str = INDEX_ENTRY_PATH,
    max_modules: int = MAX_INDEX_MODULES,
) -> list[str]:
    """Fetch the entry module and its relative imports; return the paths."""
    checked: list[str] = []
    seen: set[str] = set()
    pending = [entry]
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        if len(checked) >= max_modules:
            raise IndexReadinessError(
                f"more than {max_modules} modules in the Index module graph"
            )
        try:
            source = fetch(path)
        except IndexReadinessError:
            raise
        except OSError as exc:
            raise IndexReadinessError(f"{path}: {exc}") from exc
        if not source.strip():
            raise IndexReadinessError(f"{path}: empty response")
        seen.add(path)
        checked.append(path)
        for specifier in relative_imports(source):
            pending.append(resolve_module_path(path, specifier))
    return checked


def http_fetcher(base_url: str, timeout: float) -> Callable[[str], str]:
    """Build a fetcher for one local server, ignoring system proxies."""
    # The server usually uses a self-signed certificate on localhost.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
    )

    def fetch(path: str) -> str:
        url = f"{base_url.rstrip('/')}{path}"
        try:
            with opener.open(url, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise IndexReadinessError(f"{path}: HTTP {status}")
                body = response.read(4 * 1024 * 1024)
        except IndexReadinessError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise IndexReadinessError(f"{path}: {exc}") from exc
        return body.decode("utf-8", errors="replace")

    return fetch


def main(argv: list[str] | None = None) -> int:
    """Run the readiness check from the command line."""
    parser = argparse.ArgumentParser(
        description="Verify that the Index entry module and its imports load."
    )
    parser.add_argument(
        "--url", default="", help="Base URL, for example http://127.0.0.1:5000"
    )
    parser.add_argument("--scheme", choices=("http", "https"), default="http")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    base_url = args.url or f"{args.scheme}://127.0.0.1:{args.port}"
    try:
        checked = check_index_modules(http_fetcher(base_url, args.timeout))
    except IndexReadinessError as exc:
        print(f"❌ Index readiness check failed: {exc}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"✅ Index modules ready ({len(checked)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
