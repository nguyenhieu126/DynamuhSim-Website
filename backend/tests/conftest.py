"""Resolve the canonical Jetson package without importing its schema over PC backend."""
import sys
from pathlib import Path

# Append so the real PC backend package keeps priority over deployment DTO files.
sys.path.append(str(Path(__file__).resolve().parents[2] / "pbl6-web-bridge"))
