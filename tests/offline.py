"""Tests never read libretro-database: every Service a test builds reads an empty file of names.

names.refresh would otherwise download a system's file from GitHub whenever a test syncs a system
with a catalogue. A test that wants names sets ``svc.names_fetch`` itself (test_names.rdb)."""

from linernotes import names

EMPTY = b"RARCHDB\0" + b"\0" * 8 + b"\xc0"

names.fetch_bytes = lambda url, timeout=None: EMPTY
