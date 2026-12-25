# Paper shop, synthetic demo data

Everything here is made up. There is no such shop, no such developer and no real session.

- `project/` is a tiny project that the demo turns into a git repository.
- `sessions/` holds ten invented Claude Code transcripts. `{{PROJECT}}` stands for the path of the
  project and is filled in when the demo starts.

The developer in these sessions keeps correcting two mistakes. Nothing in the project hints at
either convention, so an agent without the rule is expected to repeat the mistake:

1. Tests run through a wrapper called `shoptest`, never through pytest directly.
2. Files in `catalog/` are never edited. Changes are listed in `pending.md` instead.

Both were chosen because they should be easy to show. The demo tests whether replay can detect an
effect when there is one. It says nothing about how often rules help on real work.
