# Shared request vocabulary for Daily Summary export.
from pydantic import BaseModel
from typing import Literal

ExportMode = Literal["time", "hours", "both"]

