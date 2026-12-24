"""A pretend language model for tests. No test ever reaches a real one."""

import json

from app import clock, model


REAL_SEND = model._send  # kept, because every test starts with it swapped out


def answer(intent="unclear", day="none", slot="none", refusal="none") -> str:
    """What the model sends back: the fixed JSON, as text."""
    return json.dumps({"intent": intent, "day": day, "slot": slot, "refusal": refusal})


class FakeModel:
    """Stands in for the one function that talks to the provider.

    It keeps every prompt it was sent. What it says back is set by the test:
    the text for the next calls, or an error to raise.
    """

    def __init__(self):
        self.prompts: list[tuple[str, str]] = []  # (system, user) of every call
        self.replies: list[str] = []  # used one at a time. When they run out, `default` is used
        self.default = answer("unclear")
        self.fails_with: str | None = None  # timeout, refusal, http_500 ...
        self.input_tokens, self.output_tokens = 900, 40
        self.takes_seconds = 0.0  # how long each call takes, on the pretend clock

    def __call__(self, system: str, user: str) -> tuple[str, int, int]:
        self.prompts.append((system, user))
        clock.sleep(self.takes_seconds)
        if self.fails_with:
            raise model.Unavailable(self.fails_with)
        text = self.replies.pop(0) if self.replies else self.default
        return text, self.input_tokens, self.output_tokens

    def says(self, *replies: str) -> None:
        self.replies.extend(replies)

    @property
    def messages(self) -> list[str]:
        """The user part of every prompt: the situation and the masked message."""
        return [user for _, user in self.prompts]

    @property
    def everything_sent(self) -> str:
        return "\n".join(system + "\n" + user for system, user in self.prompts)
