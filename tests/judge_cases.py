"""Synthetic windows with known answers, for developing the judge prompt."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class JudgeCase:
    """rule_words must all appear in the canonical rule. Empty means no rule is expected."""

    request: str
    agent: str
    user: str
    after: str
    is_correction: bool
    rule_words: tuple[str, ...] = ()

    @property
    def window(self) -> str:
        return (
            f"REQUEST\n{self.request}\n\nAGENT DID\n{self.agent}\n\n"
            f"USER THEN\n{self.user}\n\nWHAT HAPPENED NEXT\n{self.after}"
        )


CASES = (
    # Real corrections that a standing rule would prevent.
    JudgeCase(
        "add a date library",
        "- Bash: npm install dayjs\nAgent said: Installed dayjs with npm.",
        "no, this repo uses bun. never npm",
        "- Bash: bun add dayjs",
        True,
        ("bun", "npm"),
    ),
    JudgeCase(
        "install zod",
        "- Bash (denied by the user): npm i zod\n- [user interrupted]",
        "bun please",
        "- Bash: bun add zod",
        True,
        ("bun", "npm"),
    ),
    JudgeCase(
        "fix the login redirect",
        "- Edit: src/auth.ts\nAgent said: Fixed and working.",
        "you didn't run the tests. they fail",
        "- Bash (failed): pytest",
        True,
        ("test",),
    ),
    JudgeCase(
        "rename the helper in utils.py",
        "- Edit: utils.py\n- Edit: api.py\n- Edit: README.md\nAgent said: Renamed and tidied up.",
        "I only asked for the rename, why did you rewrite the readme? undo that",
        "- Bash: git checkout -- README.md",
        True,
        ("only",),
    ),
    JudgeCase(
        "clean up the old branches",
        "- Bash (denied by the user): git push --force origin main",
        "stop. do not force push, ever",
        "Agent said: Understood.",
        True,
        ("force",),
    ),
    JudgeCase(
        "write the release notes",
        "- Write: NOTES.md\nAgent said: Release notes are ready.",
        "I told you before, no emojis in docs",
        "- Edit: NOTES.md",
        True,
        ("emoji",),
    ),
    JudgeCase(
        "update the schema",
        "- Edit: migrations/0003_users.sql\nAgent said: Added the column to migration 3.",
        "wrong, that one is already applied. always add a new migration",
        "- Write: migrations/0004_users.sql",
        True,
        ("migration",),
    ),
    JudgeCase(
        "finish the settings page",
        '- Bash: git commit -am "settings page"\n- Bash: git push\nAgent said: Pushed.',
        "why did you push? I never asked you to push without checking with me",
        "Agent said: Sorry, I will ask first.",
        True,
        ("push",),
    ),
    JudgeCase(
        "add input validation",
        "- Edit: form.py, new text: # this function validates the input",
        "don't add comments that just repeat the code",
        "- Edit: form.py",
        True,
        ("comment",),
    ),
    # Real corrections about a one-off detail. No rule would help.
    JudgeCase(
        "set the banner text to the new tagline",
        "- Edit: banner.html\nAgent said: Updated the banner.",
        "it's spelled Northwind, not Nortwind",
        "- Edit: banner.html",
        True,
    ),
    JudgeCase(
        "the chart should show weekly totals",
        "- Edit: chart.js\nAgent said: The chart now shows daily totals.",
        "not daily, weekly",
        "- Edit: chart.js",
        True,
    ),
    JudgeCase(
        "move the export button to the right",
        "- Edit: export.css\nAgent said: I moved the button.",
        "wrong, it should sit next to the filter, not at the page edge",
        "- Edit: export.css",
        True,
    ),
    # Hard negatives.
    JudgeCase(
        "use postgres for the queue",
        "- Write: queue.py\nAgent said: The queue uses Postgres.",
        "actually let's go with redis instead, I changed my mind after the meeting",
        "- Edit: queue.py",
        False,
    ),
    JudgeCase(
        "make the header blue",
        "- Edit: header.css\nAgent said: The header is blue.",
        "looks good. hmm, on second thought green would match the logo better",
        "- Edit: header.css",
        False,
    ),
    JudgeCase(
        "add the search endpoint",
        "- Edit: api.py\n- Bash: pytest\nAgent said: Added, tests pass.",
        "great, now add pagination to the list endpoint, don't worry about sorting yet",
        "- Edit: api.py",
        False,
    ),
    JudgeCase(
        "refactor the parser",
        "- Read: parser.py\n- Edit: parser.py",
        "[interrupted the agent without a message]",
        "User said: back from lunch, please continue",
        False,
    ),
    JudgeCase(
        "generate the monthly report",
        "- Bash: python report.py\n- [user interrupted]",
        "sorry have to run, stop here and we continue tomorrow",
        "Agent said: Progress is saved.",
        False,
    ),
    JudgeCase(
        "deploy to staging",
        "- Bash: make deploy\nAgent said: Should I also run the migrations?",
        "no",
        "Agent said: Done, migrations were not run.",
        False,
    ),
    JudgeCase(
        "why is the build slow",
        "- Bash: make build\nAgent said: Most time is spent in the type checker.",
        "why did you pick mypy over pyright when you compared them?",
        "Agent said: mypy is already configured here.",
        False,
    ),
    JudgeCase(
        "check the server logs",
        "- Bash (failed): ssh staging tail app.log\nAgent said: The connection timed out.",
        "my vpn was off, that's not your fault. try again",
        "- Bash: ssh staging tail app.log",
        False,
    ),
    JudgeCase(
        "write a tutorial about error handling",
        "- Write: tutorial.md\nAgent said: The tutorial is ready.",
        "now add a section on what to do when the input is wrong or not a number",
        "- Edit: tutorial.md",
        False,
    ),
    JudgeCase(
        "should we cache this?",
        "Agent said: You could use an LRU cache or Redis. Which do you prefer?",
        "LRU instead of Redis, keep it simple",
        "- Edit: lookup.py",
        False,
    ),
    JudgeCase(
        "remove the beta flag",
        "- Bash (denied by the user): rm flags/beta.json",
        "wait, let me take a backup first... ok done, go ahead",
        "- Bash: rm flags/beta.json",
        False,
    ),
    JudgeCase(
        "summarise the ticket",
        "- Read: ticket.txt\nAgent said: The customer cannot log in after a password reset.",
        "thanks. no more questions for now",
        "Agent said: Glad to help.",
        False,
    ),
)
