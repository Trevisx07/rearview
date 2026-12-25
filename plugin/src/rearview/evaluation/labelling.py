"""The question loop behind the label command."""

from collections.abc import Callable, Sequence

from rearview.evaluation.sampling import draw_sample
from rearview.storage.labels import LabelItem, LabelRepository

_QUESTION = "Is the user correcting the agent? [y]es, [n]o, [s]kip, [b]ack, [q]uit: "
_ANSWERS = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "s": "skip", "skip": "skip"}
_BACK = "back"
_COMMANDS = {**_ANSWERS, "b": _BACK, "back": _BACK, "q": None, "quit": None}


class LabelSession:
    """Shows windows only. Verdicts and heuristics stay hidden so they cannot sway the answer."""

    def __init__(
        self, labels: LabelRepository, ask: Callable[[str], str], show: Callable[[str], None]
    ) -> None:
        self._labels = labels
        self._ask = ask
        self._show = show

    def run(self, sample_size: int) -> None:
        """Ask about each open candidate. Every answer is saved at once."""
        if self._labels.progress() == (0, 0):
            self._labels.save_sample(draw_sample(self._labels.judged(), sample_size))
        sample = self._labels.sample()
        position = _next_open(sample, 0)
        while position < len(sample):
            reply = self._ask_about(sample[position], len(sample))
            if reply is None:
                return
            if reply == _BACK:
                position = max(position - 1, 0)
                continue
            self._labels.answer(sample[position].candidate_id, reply)
            sample = self._labels.sample()
            position = _next_open(sample, position + 1)

    def change(self, number: int) -> bool:
        """Ask again about one numbered candidate. Returns False if there is no such number."""
        sample = self._labels.sample()
        if not 1 <= number <= len(sample):
            return False
        item = sample[number - 1]
        reply = self._ask_about(item, len(sample))
        if reply in _ANSWERS.values():
            self._labels.answer(item.candidate_id, str(reply))
        return True

    def _ask_about(self, item: LabelItem, total: int) -> str | None:
        """Return an answer, a request to go back, or None to stop."""
        self._show(f"\n{item.number} of {total}\n\n{item.window}\n")
        if item.answer:
            self._show(f"Current answer: {item.answer}")
        while True:
            try:
                reply = self._ask(_QUESTION).strip().lower()
            except (EOFError, KeyboardInterrupt):
                return None
            if reply in _COMMANDS:
                return _COMMANDS[reply]


def _next_open(sample: Sequence[LabelItem], start: int) -> int:
    """The next candidate without an answer, or the end of the sample."""
    for position in range(start, len(sample)):
        if sample[position].answer is None:
            return position
    return len(sample)
