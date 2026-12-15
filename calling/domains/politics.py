# -*- coding: utf-8 -*-
"""内政决议、政治理念/法案、推荐理念及顾问聘用领域 Mixin（薄门面）。"""
from __future__ import annotations

from ._pol_decisions import PoliticsDecisionsMixin
from ._pol_idea_catalog import PoliticsIdeaCatalogMixin
from ._pol_ideas_read import PoliticsIdeasReadMixin
from ._pol_ideas_write import PoliticsIdeasWriteMixin
from ._shared import (
    CO_DECISIONS,
    CO_POLITICS,
    DECISION_NAME,
    DS_ACTIVE,
    DS_ALL,
    DS_RUNNING,
    DS_VISIBLE,
    IDEA_NAME,
    PL_ACTIVE_IDEAS,
    PL_ALL_IDEAS,
    PL_PARTIES,
    _arr,
    _count,
    item_name,
    read_scoped,
)


class PoliticsMixin(
    PoliticsDecisionsMixin,
    PoliticsIdeasReadMixin,
    PoliticsIdeaCatalogMixin,
    PoliticsIdeasWriteMixin,
):
    """内政决议、政治理念/法案、推荐理念及顾问聘用领域 Mixin。"""


__all__ = [
    "PoliticsMixin",
    "PoliticsDecisionsMixin",
    "PoliticsIdeasReadMixin",
    "PoliticsIdeaCatalogMixin",
    "PoliticsIdeasWriteMixin",
    "CO_DECISIONS",
    "CO_POLITICS",
    "DECISION_NAME",
    "DS_ACTIVE",
    "DS_ALL",
    "DS_RUNNING",
    "DS_VISIBLE",
    "IDEA_NAME",
    "PL_ACTIVE_IDEAS",
    "PL_ALL_IDEAS",
    "PL_PARTIES",
    "_arr",
    "_count",
    "item_name",
    "read_scoped",
]
