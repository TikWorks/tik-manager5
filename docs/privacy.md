# Privacy

Tik Manager 5 sends nothing about you or your work anywhere by itself: no telemetry, no
usage statistics, no crash reports, no account. The installers make no network calls.

It contacts a server only when you set one up, and only that server:

- **Update check** (off by default; Settings > Updates): reads the list of releases from
  GitHub (`api.github.com/repos/TikWorks/tik-manager5/releases`), or from your studio's own
  feed when one is set. GitHub's privacy statement applies to that request.
- **Production trackers** (Kitsu, ftrack, Flow Production Tracking): the tracker server you
  log in to, with the login you give it.
- **Relay and gateway:** the relay or gateway your studio runs.

**Help > Report a Problem** opens your web browser on a prefilled GitHub issue (or your
studio's own desk). Nothing is sent until you submit it there.

Projects, records and settings stay in your project folders, your studio folder and your
user profile. Uninstalling removes the program and the DCC integrations it installed; it
leaves your projects alone.
