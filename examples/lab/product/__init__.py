"""Локальный учебный CI."""
from .client import Client, LegacyClient
from .lab import Gate, Lab

__all__ = ['Client', 'LegacyClient', 'Gate', 'Lab']
