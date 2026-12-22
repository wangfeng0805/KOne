"""字段级字面检索倒排值表。"""
from sqlalchemy import Column, ForeignKey, Integer, Table, Text

from ..db import Base

case_search_values = Table(
    "case_search_values",
    Base.metadata,
    Column("case_id", ForeignKey("test_cases.id", ondelete="CASCADE"), primary_key=True),
    Column("field", Text, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("value", Text, nullable=False),
)
