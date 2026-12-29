from collections import Counter


_COMPREHENSION = ("<genexpr>", "<listcomp>", "<dictcomp>", "<setcomp>")


class Profile:
    """Per-function sample counts of one snapshot. A function is (file, name)."""

    __slots__ = ("self_", "total", "lines", "samples", "bad_lines", "has_tasks")

    def __init__(self):
        self.self_: Counter = Counter()  
        self.total: Counter = Counter()  
        self.lines: Counter = Counter()   
        self.samples = 0
        self.bad_lines = 0
        self.has_tasks = False