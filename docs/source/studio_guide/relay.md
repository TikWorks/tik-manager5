# The relay, for synced folders

**You need this only if** your team shares a project through Dropbox, Google Drive, OneDrive, Syncthing or
the like. On a normal file server, skip it.

## Why

On a synced folder, two people can save at the same moment and both get version 6. The sync program
notices only later, and renames one of them to a "conflicted copy". The relay is a small program that hands
out the numbers from one place, so that cannot happen.

```{tik-diagram} relay
```

It never sees your files. It keeps the last number of each work, and nothing about names, people or paths.

## Set it up

1. **Pick a machine that stays on** and that everyone can reach: a NAS, a cheap VPS, a
   small server or one always-on workstation. It needs very little: one SQLite file and
   tiny requests.
2. **Unpack the server package**, `tik-manager5-server-<version>-win-x64.zip` (or
   `-linux-x64.tar.gz`). It carries its own Python, so nothing else needs installing.
3. **Start it:**

   ```
   bin\tik-relay serve --db D:\relay\relay.sqlite3 --host 0.0.0.0 --port 8765
   ```

   Without `--host` it only answers on that machine, which is fine for a trial.
4. **Networking.** On a LAN or a VPN, allow port 8765 through the firewall. If artists
   reach it over the internet, put it behind HTTPS with any reverse proxy (Caddy, nginx,
   IIS) and a certificate for a name such as `relay.mystudio.com`. The relay has no HTTPS
   of its own: its signatures prove who asked, but they do not hide the traffic.
5. **Add the project:**

   ```
   bin\tik-relay add-project D:\Dropbox\MyShow --db D:\relay\relay.sqlite3
   ```

   It prints the project's **secret**, a long password.
6. **Point the project at the relay**, once, from your own machine:

   ```
   tik relay use D:\Dropbox\MyShow --url https://relay.mystudio.com --secret <the secret>
   ```

   The address is written into the project's records and reaches every machine when the
   folder syncs. The secret is not: it lives only in each person's own settings file.
7. **Send the secret privately** to each artist (a password manager or a direct message),
   never inside the project folder.
8. **Keep it running.** Start it at boot yourself (Task Scheduler or NSSM on Windows,
   systemd on Linux) and back up the `.sqlite3` file: it remembers the numbers. While the
   relay is down, nobody can save a new version of that project.
9. **Later changes.** If the secret leaks, run `add-project` again and everyone runs
   `tik relay use <folder> --secret <new secret>`. To stop using the relay for the whole
   team: `tik relay disable <folder>`. To take a project off the relay itself (its secret
   stops working): `bin\tik-relay remove-project <folder> --db ...`.

## What an artist does

1. **Let the project folder sync** to your machine.
2. **Save the secret once:**

   ```
   tik relay use D:\Dropbox\MyShow --secret <the secret>
   ```

   It goes into a file only your login can read (`%APPDATA%\Tik\relay.json`,
   `~/.config/tik/relay.json`). There is no hub field for it yet.
3. **Day to day, nothing changes.** Save, increment and publish as before, from the hub or
   the DCC menu. The hub's status bar shows **Relay connected**.
4. **If the relay is down**, the save stops before anything is written, with a message
   that the relay is unreachable, and the chip turns red. Wait for it to come back and save
   again. This is on purpose: quietly falling back is how duplicate `v006` files come back.
5. **If you must keep working without it**, turn on offline mode for your machine, and off
   again when the relay is back:

   ```
   tik relay offline D:\Dropbox\MyShow on
   tik relay offline D:\Dropbox\MyShow off
   ```

   While it is on, saves use claim files alone and are marked offline, so two people can
   get the same number again; `tik verify` lists any duplicate. Once it is off, the relay
   starts above every number your machine has seen.
