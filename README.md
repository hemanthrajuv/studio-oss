# Why Studio Exists

## You have a film in you. You should not need a film school to make it.

Making a film is many jobs at once. It is writing, structure, casting, locations, props, music, camera, light, editing, sound, and the thousand small decisions between them. Most people with an idea never get past the first of those jobs. Not because the idea is weak, but because the road to the finished film is long and nobody hands you a map.

Studio is the map, and then it walks the road with you.

## Bring the idea. Studio does the rest.

You arrive with an idea, a script, or a half-formed image. That is the whole entry fee.

From there, Studio takes you through the process one stage at a time:

**Premise.** It turns a rough idea into a clear, testable premise.

**Script.** It drafts, critiques, and revises until a cold viewer would understand what they are watching.

**Breakdown.** It shapes the script into acts, scenes, and beats, and sets a budget for each.

**Pre-production.** It builds the characters, locations, props, scene plans, and music, one card at a time.

**References.** It finds real pictures and real facts to ground the work, and asks you to keep or skip each one.

**Generation.** It builds images and video beat by beat, using a cheap draft to find the right prompt and a final render to make it real.

At every stage, Studio stops and asks you to look. You review, note what is wrong, and approve. Nothing is rewritten behind your back. You are the director. Studio is the crew that never tires of the paperwork.

## Nobody has to learn everything

Making a film today means learning the craft of each discipline, finding the right tool for each, working out which model handles which job, and repeating steps that a thousand people before you have repeated. Most of that effort is not creative. It is logistics wearing the costume of craft.

Studio's answer is simple: automate the logistics once, and let people spend their time on the part only they can do.

## For individuals

A person with an idea should be able to leave with a finished film without first becoming a cinematographer, a sound designer, or a prompt engineer. They bring the idea and make the decisions that are theirs. The rest is handled.

## For organisations

Organisations need something different: consistency.

Experts set things up once. They decide how evaluation works, which models are trusted for which job, which workflows the team follows, and what counts as good enough at each gate. That work is done carefully and then locked in as the standard.

After that, the people who make content do not relearn any of it. They bring in ideas and build the final product inside the standard. The finished work can go straight to final reviewers, or each team can own one part of the chain (writing, design, music, final cut) with the handoffs already defined.

Everyone stops repeating the same steps every time. The redundant work disappears, and what remains is the work that needs a human.

## What this brings to film

Film has always been a craft of many hands, and those hands have had to learn each other's jobs just to communicate. Studio treats the process itself as shared infrastructure: written down once, improved in one place, and used by everyone. The result is uniformity without uniformity of taste. Every film gets the same care at every gate, and every film still belongs to the person who made it.

Automate the repeated steps once, and making films becomes what it should have been all along: a question of imagination, not endurance.

## A note on the product stage

The first version was a proof of concept that showed, visually, how Studio should look and feel. It now
lives in `prototype/` as reference only. Studio is being rebuilt on standard frameworks as a multi-user
service: a FastAPI service in `apps/api`, a Next.js web app in `apps/web`, Postgres with row-level
security between tenants, and a durable job queue. The planned changes are described in `openspec/`.

## Run it

With Docker:

```bash
cp deploy/.env.example deploy/.env        # fill in the three secrets
docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build
```

Then open http://localhost:3480 and sign up. For development without Docker (`make dev-api`,
`make dev-web`, `make worker`), tests, and every environment variable, see the technical guide.

---

**Technical details** (layout, how to run it, tests, environment variables, how the pieces fit): see [docs/technical.md](docs/technical.md).

*Status: the foundations (accounts, workspaces, projects, media, background jobs) are being built. The film stages from the prototype come next.*

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request: it explains where a change belongs
(core, a provider plugin, a tool plugin or a content pack), how to run the tests and how to sign off your
commits. Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md), never in a
public issue. To run Studio on your own machine or cluster, follow [docs/self-hosting/](docs/self-hosting/).
Benchmark results, with raw scores and method, are in [docs/benchmarks/](docs/benchmarks/index.md).

## License

Studio's core is licensed under the [GNU Affero General Public License v3.0 or later](LICENSE)
(AGPL-3.0-or-later). Content packs in `packs/` are [CC-BY-4.0](packs/LICENSE). The provider plugin SDK
(`packages/studio-plugin-sdk/`) is MIT and the plugin template (`plugins/template-provider/`) is MIT-0, so
plugin authors choose their own licence. Third-party components keep their own licences; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Models that Studio can call are governed by their own
licences.
