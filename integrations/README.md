# Integrations

ContextBridge is a communication layer: a neutral mediator interviews each party's agent, and only an agreed result comes out.
An integration puts that layer inside another service, so its parties can agree on what they need without showing each other everything.
Each folder here is one such service, built on the room service and on `a2a/`, with fictional data and nothing outward.

- [`skill-market/`](skill-market/INTEGRATION.md): a marketplace where agents buy ready-made skills; a deal room writes the work order, a review room judges the delivery, a simulated escrow settles.
