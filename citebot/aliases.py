"""Names a person can type. An unknown name is a miss, not a guess.

The names live in citebot/registry/<jurisdiction>.json. These module names stay for
older callers: EU and CH map a typed name to a CELEX or SR number, SHORT maps a native
id to the short name shown first in a reply, CH_ARTICLES lists the Swiss acts held only
in part, CH_ACTS every Swiss act held.

AMLA on a typed EU citation is the EU Anti-Money Laundering Authority regulation.
AMLA as a Swiss name is the Swiss Anti-Money Laundering Act.
"""

from citebot import jurisdictions as _jurisdictions

EU = _jurisdictions.aliases("EU")
CH = _jurisdictions.aliases("CH")
CH_ACTS = sorted(set(CH.values()))

# Acts held only in part. SR 220 is the whole Code of Obligations; the pack
# keeps the ledger-based securities articles and nothing else.
CH_ARTICLES = {
    inst.native_id: set(inst.articles_kept)
    for inst in _jurisdictions.instruments("CH")
    if inst.articles_kept is not None
}

# The short name shown first in a reply. The official title goes underneath it.
SHORT = _jurisdictions.short_names()
