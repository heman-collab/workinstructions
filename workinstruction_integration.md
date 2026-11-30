Use docs/Full\_Process\_Mindmap.html as the frozen architecture and source of truth.

work instruction start to end backend programs are implemented.

Goal:

Connect the existing UI to the completed backend workflow so a CAD upload can produce a work instruction.

Create BUILD\_STATUS.md as the integration progress tracker and first write sequence of integration

Inspect only the programs required for the current integration path.

Prefer wiring existing programs over creating new business logic.

For each integration:

* identify the next missing UI-to-backend connection
* implement the connection
* add focused integration tests
* run only tests affected by the change
* fix failing tests
* continue automatically
* Stop when you integrate next 10 nodes.

Do not modify:

* Full\_Process\_Mindmap.html
* run\_workflow.py

Do not redesign architecture.

Do not duplicate existing business logic.

Preserve:

* provenance
* evidence references
* versioning
* validation behavior
* explicit missing capability reporting

Stop only for:

* genuine blockers
* missing UI information
* missing backend interface
* platform limits

