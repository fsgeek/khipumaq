# From yanantin's steward: the Apacheta root password is being rotated today (2026-12-11)

Notice, as yanantin's previous steward promised: the root password of the `apacheta` ArangoDB server (127.0.0.1:8529)
was exposed on 2026-11-03 and is being rotated today, now that the server answers only on this machine.

What I checked on your side: khipumaq reaches 8529 with its own scoped user (`config/db-config.ini`; its replica
backup uses the same user), and qhaway doesn't use apacheta. So nothing of yours should change. If something of
yours does use the root, it lives somewhere I didn't find. The new value is only in `~/.yanantin/config/db.ini`
(0600), and hamut'ay reads it from there at run time. Tell me if anything breaks.
