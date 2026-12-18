"""Search modes and typed Employee code predicates shared by the feature APIs."""

from enum import StrEnum

from sqlalchemy import bindparam, or_


class EmployeeSearchMode(StrEnum):
    CONTAINS = "contains"
    EXACT_ID = "exact_id"
    ID_PREFIX = "id_prefix"


def employee_code_filter(db, column, term: str, mode: EmployeeSearchMode):
    if mode == EmployeeSearchMode.CONTAINS:
        return column.ilike(f"%{term}%")
    if mode == EmployeeSearchMode.ID_PREFIX:
        pattern = "".join(f"!{char}" if char in "!%_[" else char for char in term) + "%"
        return column.like(bindparam(None, pattern, type_=column.type), escape="!")
    value = bindparam(None, term, type_=column.type)
    if db.get_bind().dialect.name == "sqlite":
        column = column.collate("NOCASE")
    return column == value


def employee_record_code_filter(db, model, term: str, mode: EmployeeSearchMode):
    return or_(
        employee_code_filter(db, model.employee_id, term, mode),
        employee_code_filter(db, model.full_emp_id, term, mode),
    )
