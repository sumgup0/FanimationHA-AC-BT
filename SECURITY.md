# Security Policy

## Supported versions

Security fixes go into the latest release only. Please update to the
[latest release](https://github.com/sumgup0/FanimationHA-AC-BT/releases/latest)
and check that the problem is still there before reporting it.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Report it privately through GitHub:
[**Report a vulnerability**](https://github.com/sumgup0/FanimationHA-AC-BT/security/advisories/new).
You need a GitHub account, and only you and the maintainer can see the report.

Please include:

- the integration version and your Home Assistant version
- what an attacker could do, and what access they need (for example, being in
  Bluetooth range or having a Home Assistant login)
- steps to reproduce, or a proof of concept
- relevant logs or a diagnostics download, if you have them

Logs contain your fan's Bluetooth MAC address, and diagnostics contain the name
you gave the fan. Remove anything you would rather not share.

## What to expect

This is a hobby project with one maintainer. I aim to acknowledge reports within
7 days and will keep you updated in the private report. Once a fix is released, I
will publish a security advisory and credit you, unless you prefer to stay
anonymous. Please keep the details private until then.

## Scope

In scope: the integration code in `custom_components/fanimation/`, the scripts in
`tools/`, and this repository's workflows and releases.

Out of scope:

- **The fan's own Bluetooth security.** The BTCR9 receiver accepts connections
  without pairing or authentication, so anyone in Bluetooth range can control the
  fan, with or without this integration. That is how the hardware works and cannot
  be fixed here. A way for this integration to make that exposure worse is in scope.
- **Home Assistant itself.** Follow the
  [Home Assistant security policy](https://www.home-assistant.io/security/).
- **HACS, Bluetooth libraries, and other dependencies.** Report these to the
  project concerned, unless the problem is in how this integration uses them.

For ordinary bugs, please
[open an issue](https://github.com/sumgup0/FanimationHA-AC-BT/issues).
