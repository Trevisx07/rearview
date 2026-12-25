"""The question loop behind the label command."""

from collections.abc import Callable

from rearview.evaluation.sampling import draw_sample
from rearview.storage import LabelRepository

_QUESTION = "Is the user correcting the agent? [y]es, [n]o, [s]kip, [q]uit: "
_ANSWERS = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "s": "skip", "skip": "skip"}
_QUIT = frozenset({"q", "quit"})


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
        done, total = self._labels.progress()
        for number, candidate in enumerate(self._labels.unlabelled(), start=done + 1):
            self._show(f"\n{number} of {total}\n\n{candidate.window}\n")
            answer = self._read_answer()
            if answer is None:
                return
            self._labels.answer(candidate.candidate_id, answer)

    def _read_answer(self) -> str | None:
        while True:
            try:
                reply = self._ask(_QUESTION).strip().lower()
            except (EOFError, KeyboardInterrupt):
                return None
            if reply in _QUIT:
                return None
            if reply in _ANSWERS:
                return _ANSWERS[reply]
