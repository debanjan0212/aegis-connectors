# aegis-connectors

The hands and eyes of Aegis: one MCP server per outside system. Reading and changing are separate servers with separate credentials.

> **Status: not started.** This repository holds the name for a planned piece of [Aegis](https://github.com/debanjan0212/aegis-war-room).
> Nothing runs from here yet. Today this code lives in `aegis/connectors/` (the simulator and the OpenTelemetry Demo connector), `scenarios/` and `config/otel-demo.yaml` in aegis-war-room.

Part of the Aegis family: [aegis-war-room](https://github.com/debanjan0212/aegis-war-room) (the orchestrator, and the family's front door) ·
[aegis-web](https://github.com/debanjan0212/aegis-web) (the sign-in console) · [aegis-infra](https://github.com/debanjan0212/aegis-infra) ·
[aegis-deploy](https://github.com/debanjan0212/aegis-deploy) · [aegis-pipelines](https://github.com/debanjan0212/aegis-pipelines). How they fit together:
[debanjan0212.github.io](https://debanjan0212.github.io/architecture/).

## When it starts

| | |
|---|---|
| **Phase** | 2 of the [roadmap](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/ROADMAP.md) |
| **Added when** | The third connector is written. |
| **Needs first** | aegis-contracts published; a read-only account on each system. Where the system's maker already ships an MCP server (Grafana does), use theirs. |
| **Publishes** | One image per MCP server. |

A repository is added only when its trigger is met: each one costs something to run, to secure and to explain.

## What will live here

```text
aegis-connectors/
├── servers/
│   ├── metrics/          read
│   ├── logs/             read
│   ├── traces/           read
│   ├── changes/          read: flags, releases, config history
│   ├── kubernetes/       read
│   ├── notify/           write, low risk: Slack, Teams, PagerDuty
│   └── actions/          write: the approved action only; refuses any call without a valid approval token
├── simulator/            the pretend system and its scenarios, as an MCP server
├── common/               name checks, limits, the audit hook
└── tests/                each server tested against recorded answers
```

## Done when

No agent holds a credential for an outside system, investigators cannot reach the `actions` server at the network level, and the simulator can replace any real server in a test.

## Read more

- The design, step by step: [BLUEPRINT §2.7](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/BLUEPRINT.md#27-aegis-connectors-the-hands-and-eyes)
- Where it fits and when: [ROADMAP](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/ROADMAP.md)
- The order the repositories are built in: [BLUEPRINT §3.1](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/BLUEPRINT.md#31-the-order-to-build-in)

MIT licence.
