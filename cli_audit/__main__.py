# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH
"""Entry point for the ``cli-audit`` console script and ``python -m cli_audit``.

The CLI dispatcher lives in the top-level module ``audit`` (audit.py), which
the wheel installs next to this package.
"""

import sys


def main() -> int:
    """Run the audit CLI and return its exit code."""
    from audit import main as audit_main

    try:
        return audit_main()
    except KeyboardInterrupt:
        print("\nInterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
