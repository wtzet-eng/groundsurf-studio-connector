"""Application-independent scientific orchestration. Standard library only.

Hosts own the human review authority; providers receive proposals only.
Importing this package neither imports QGIS nor starts any process.
"""
from .workflow import create_session
from .registry import catalogue, propose

__all__ = ['create_session', 'catalogue', 'propose']
