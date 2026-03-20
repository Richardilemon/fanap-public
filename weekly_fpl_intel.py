#!/usr/bin/env python3
"""
weekly_fpl_intel.py — Standalone FPL Content Creation Tool

Usage:
  python weekly_fpl_intel.py --pre              # Pre-GW snapshot + report
  python weekly_fpl_intel.py --post             # Post-GW analysis
  python weekly_fpl_intel.py --report           # Generate markdown report
  python weekly_fpl_intel.py --pre --gw 27      # Override GW number
  python weekly_fpl_intel.py --pre --quiet      # Save JSON only, no terminal output
"""

from intel.pipeline import main

if __name__ == '__main__':
    main()
