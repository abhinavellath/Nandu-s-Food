#!/usr/bin/env python3
"""Run the daily AI Business Analyst pipeline."""

import sys
from pathlib import Path

# Allow running as: python scripts/run_agent.py [YYYY-MM-DD]
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.pipeline.daily_run import main

if __name__ == "__main__":
  date_arg = sys.argv[1] if len(sys.argv) > 1 else None
  main(date_arg)
