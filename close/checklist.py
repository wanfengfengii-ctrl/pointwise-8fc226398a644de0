from collections.abc import Iterable
from dataclasses import dataclass

from issue.permits import PermitRecord


@dataclass(frozen=True)
class CloseChecklist:
    pending: tuple[str, ...]
    settled: tuple[PermitRecord, ...]


def collect_checklist(records: Iterable[PermitRecord]) -> CloseChecklist:
    pending = []
    settled = []
    for record in records:
        if record.outcome is None:
            pending.append(record.permit.permit_id)
        else:
            settled.append(record)
    return CloseChecklist(tuple(pending), tuple(settled))
