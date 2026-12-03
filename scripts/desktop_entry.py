"""Entry point for the self-contained desktop bundle."""

import os
import ssl

import certifi

from nonsul_review.grading.app import main

if __name__ == "__main__":
    # A bundled Python may reference the build machine's OpenSSL CA file.
    if not ssl.get_default_verify_paths().cafile:
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    raise SystemExit(main())
