# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entry point: python -m studio.worker --pools llm,gen,render"""
from studio.jobs.worker import main

if __name__ == "__main__":
    main()
