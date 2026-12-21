# 0006. The demo runs on Cloudflare Containers, behind a Worker that owns the container

- Status: Accepted
- Date: 2026-12-21

## Context

The demo service ([ADR 0005](0005-a-demo-service-that-runs-the-evaluated-agent.md)) is a container that needs a host, and the spec puts a front door in front of it. Three hosts were compared from their own documentation ([spec §12.1](../specs/live-demo.md#121-host-comparison)): Cloud Run, Cloudflare Containers and Fly.io. Cloud Run was proposed because it is expected to cost nothing at this volume. The owner chose Cloudflare Containers.

## Decision

- **The service runs as a Cloudflare Container owned by a Durable Object, `Demo`, in the front door Worker.** One Worker, one Durable Object instance, one container. Configuration is `wrangler.jsonc` at the repo root; the Worker's code is in `frontdoor/`.
- **The container has no address of its own.** Only the Durable Object can reach it. The shared secret of ADR 0005 stays as a second lock: the Durable Object makes a new one each time it starts the container and passes it in the environment, so nobody has to create, store or rotate it.
- **The Durable Object keeps the counters** (per visitor and per day) in its own SQLite storage. Checking and counting happen without an `await` in between, so two requests cannot both take the last question of the day. No KV, no second store.
- **The model key is a secret of the Worker**, passed to the container's environment at start. The container is started with internet access because the service calls the model provider.
- **Wrangler, not the newer `cf` CLI**, because the owner's other Workers use it. This is easy to change.
- **The image is built from the `Dockerfile` by Workers Builds**, since the owner's laptop has no Docker. The marts file is downloaded at build time and pinned by checksum.

## Options considered

- **Cloud Run.** Cheapest and most mature. Rejected by the owner in favour of one vendor and a service that is not on the internet. It would have needed a Google Cloud account and left the shared secret as the only lock.
- **Fly.io.** No advantage over the other two here.
- **Counters in KV.** Not atomic: two requests can read the same count. The Durable Object is already there.
- **Keeping the key out of the container**, by starting it without internet access and intercepting its calls to the provider in the Worker, which would add the key. Possible with the platform's outbound interception, and a real gain; not done now because the container must then trust an injected certificate and the path is untested. Worth revisiting.

## Consequences

- Cloudflare Containers is in open beta. Its API changed shortly before this was written (from a `Container` class to the Durable Object container API used here), and may change again.
- The Workers Paid plan is needed, a fixed monthly cost for a demo. Memory is billed while the container is awake; it sleeps two minutes after the last question.
- Nothing here was run on Cloudflare yet. The Worker's logic is tested in Node and its configuration passes Wrangler's validation; the image build, the start of the container, and streaming through the Durable Object are verified at the first deploy.
- The repo now has a Node toolchain (`package.json`) next to the Python one, for the Worker only.
