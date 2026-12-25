# Security

Please report a vulnerability in private, with "Report a vulnerability" on the Security tab of the
repository. Do not open a public issue. Only the latest version gets fixes.

These are especially worth a report:

- A replay that writes outside its copy, runs a program or reaches the network.
- A secret of a common format that is stored without being redacted.
- An HTML report that loads something or runs a script.
- `apply` or `unapply` changing anything outside the marked block.

Replays rely on the permission checks of Claude Code and are not an operating system sandbox.
[docs/architecture.md](docs/architecture.md) has the threat model. Redaction covers known formats
only, so treat the database as private.
