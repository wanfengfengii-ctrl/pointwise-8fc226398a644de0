from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ApplyReceipt:
    permit_id: str
    seat: str
    window: str
    receipt_id: str
    sequence: int


@dataclass(frozen=True)
class ReturnReceipt:
    permit_id: str
    seat: str
    receipt_id: str
    sequence: int


Outcome = ApplyReceipt | ReturnReceipt


def encode_outcome(outcome: Outcome) -> dict:
    state = 'applied' if isinstance(outcome, ApplyReceipt) else 'returned'
    return {'state': state, **asdict(outcome)}


def decode_outcome(value) -> Outcome:
    if not isinstance(value, dict):
        raise ValueError('outcome must be an object')
    state = value.get('state')
    fields = ['permit_id', 'seat', 'receipt_id']
    if state == 'applied':
        fields.append('window')
        receipt_class = ApplyReceipt
    elif state == 'returned':
        receipt_class = ReturnReceipt
    else:
        raise ValueError('unknown outcome state')
    if set(value) != set(fields) | {'state', 'sequence'}:
        raise ValueError('unexpected outcome fields')
    names = {field: value[field] for field in fields}
    if any(not isinstance(name, str) or not name or name.strip() != name for name in names.values()):
        raise ValueError('invalid outcome identity')
    sequence = value['sequence']
    if type(sequence) is not int or sequence < 1:
        raise ValueError('invalid station sequence')
    return receipt_class(**names, sequence=sequence)
