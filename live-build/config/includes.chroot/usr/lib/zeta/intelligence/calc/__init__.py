# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: exact answers worked out by code (6.0).

The pure engines behind the «compute» capability (agent/cap_compute.py):

  numwords.py         numbers in words (Italian, English) both ways, roman numerals
  symbolic.py         equations, derivatives, integrals, limits, sums: a safe
                      parser here, SymPy in a separate process with limits
  symbolic_worker.py  that process (never imported by ZETA itself)
  physics.py          a few school formulas with units, CODATA constants

Nothing here reads the clock, the network or the user's files, and nothing
here phrases an answer: the capability does, with tr().
"""
