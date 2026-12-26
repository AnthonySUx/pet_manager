"""Columns shared by space records that can be restored."""

from datetime import datetime

from sqlalchemy import DateTime, Integer
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column


class Trashable:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime().with_variant(DATETIME(fsp=6), "mysql"))
    deleted_by_member_id: Mapped[int | None] = mapped_column(Integer)
