# Protect the studio folder

With [guardrails](people-and-roles.md#how-strict-it-is), Tik Manager checks roles, but the studio folder is
still made of files. If you let only admins write to it, the file server protects your people,
roles and settings too.

## 1. Set the permissions

Let Tik Manager write the commands for you. This prints them and changes nothing:

```
tik access acl-plan --admins "NORTHLIGHT\tik-admins" --artists "NORTHLIGHT\tik-artists"
```

Then run them on the file server. They look like this:

::::{tab-set}
:::{tab-item} Windows server
```
icacls "\\nas\studio" /inheritance:r /grant:r "NORTHLIGHT\tik-admins:(OI)(CI)F" "NORTHLIGHT\tik-artists:(OI)(CI)RX" "SYSTEM:(OI)(CI)F" /T
```
:::
:::{tab-item} Linux or macOS server
```
chown -R root:tik-admins /srv/studio
chmod -R u=rwX,g=rwX,o=rX /srv/studio
find /srv/studio -type d -exec chmod g+s {} +
```
The owner of a file can always make it writable again, so nothing in there may belong to an
artist.
:::
::::

## 2. Prove it

Log in as an **artist** and run:

```
tik studio check
```

It tries to write into each part of the folder and says **Protected** only when every attempt is refused.
Run as an admin it says *Not proven*, because an admin is allowed to write.

Project folders stay writable, because artists have to save there.

## Approve plugins

A plugin in the studio or project folder runs inside everybody's application. So it only runs once an admin
has approved it, and any change to the file needs a new approval.

```{image} /images/hub/settings-approval.webp
:alt: The Plugin approval page
```

Do it in **Settings > Studio > Plugin approval**, or with `tik studio approve-plugins`. A plugin that waits
for approval is named in the Publish window, with the reason.

## Check a project

```
tik verify /projects/The_Lighthouse
```

This checks every record, publish and marker, and lists published files that somebody made
writable. Run it after restoring a backup. It ends with exit code 1 when something is wrong, so a script can
watch it.
