"""Half-open UTC millisecond windows and chronological walk-forward plans."""
from dataclasses import dataclass, asdict

DAY = 86_400_000


@dataclass(frozen=True)
class Window:
    train: tuple[int,int]
    validation: tuple[int,int]
    test: tuple[int,int]

    def __post_init__(self):
        a,b,c = self.train,self.validation,self.test
        if any(type(x) is not int for pair in (a,b,c) for x in pair):
            raise ValueError("Windows require integer UTC milliseconds")
        if not a[0]<a[1]<=b[0]<b[1]<=c[0]<c[1]:
            raise ValueError("Windows must be chronological and disjoint")

    def to_dict(self): return asdict(self)


def walk_forward(start, end, train_ms, validation_ms, test_ms, *, embargo_ms=0, expanding=False):
    if any(type(x) is not int for x in (start,end,train_ms,validation_ms,test_ms,embargo_ms)):
        raise ValueError("Integer millisecond windows required")
    if start >= end or min(train_ms,validation_ms,test_ms) <= 0 or embargo_ms < 0:
        raise ValueError("Invalid split lengths")
    result = []
    cursor = start
    while True:
        train_end = cursor+train_ms
        val_start = train_end+embargo_ms
        val_end = val_start+validation_ms
        test_start = val_end+embargo_ms
        if test_start+test_ms > end: break
        result.append(Window((start if expanding else cursor,train_end),(val_start,val_end),
                             (test_start,test_start+test_ms)))
        # Validation windows must never intersect an earlier protected test.
        cursor += validation_ms + test_ms + 2*embargo_ms
    return tuple(result)
