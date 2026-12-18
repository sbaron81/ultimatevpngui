#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Launcher do UltimateVPNGUI."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ultimatevpngui.app import main

if __name__ == "__main__":
    main()
