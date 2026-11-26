"""Shared contracts for the two backends (Computer 1 control, Computer 2 distribution).

Nothing in this package talks to a database, a network or a device. Both
backends import the same definitions so that the bytes they exchange are
constructed identically on each side.
"""

CONTRACT_VERSION = "1.0"
SOFTWARE_VERSION = "0.1.0"
