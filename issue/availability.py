from collections.abc import Iterable

from issue.permits import PermitRecord
from station.receipts import ApplyReceipt


def protected_windows(record: PermitRecord) -> tuple[str, ...]:
    if record.outcome is None:
        return record.permit.windows
    if isinstance(record.outcome, ApplyReceipt):
        return (record.outcome.window,)
    return ()


def find_conflicting_windows(records: Iterable[PermitRecord],
                             requested: tuple[str, ...]) -> tuple[str, ...]:
    occupied = {window for record in records for window in protected_windows(record)}
    return tuple(window for window in requested if window in occupied)
