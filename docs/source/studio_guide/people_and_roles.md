# People and roles

## Add people

Open **Settings > Studio > People** and click **Add person...** Give their name and the login they use on
their computer.

```{image} /images/hub/settings-people.webp
:alt: The People page: a table with name, role, logins and status
```

There are no passwords. Tik Manager knows people by the login of their computer, so their name is right in
every application without signing in anywhere. Someone with two logins gets both on the same
line, with **Bind login...**

When someone leaves, choose **Deactivate**. Their work keeps their name.

## Give them a role

```{tik-roles}
```

- An **artist** can delete and rename their own unpublished work, but not other people's.
- A role can count for the whole studio, or for one part of a project. Give someone **Lead** on
  *SQ010* and they lead that sequence, and stay an artist everywhere else.

For the whole studio, use **Set role...** on the People page. For one project or a part of it, use
**Settings > Project > Access**:

```{image} /images/hub/settings-access.webp
:alt: The Access page of a project
```

Nobody can change their own role or give out more than they have, and a studio always keeps at least one owner.

## How strict it is

The **access mode** at the top of the People page decides whether roles are checked:

| Mode | What it means |
|---|---|
| **Open** | Nothing is refused. Everything still says who did it. |
| **Guardrails** | Roles are checked everywhere in Tik Manager. This prevents mistakes. It is not a lock: someone who can write to the folder can still change files by hand. |
| **Enforced** | Nobody writes directly, everything goes through a server. **Do not use this yet**: the server for people inside the studio is not built. |

A new studio starts with **Guardrails**, and that suits most. What each mode really protects you from is
in [What is protected](security_model.md).

The hub greys out what someone may not do, and says which role it takes.

:::{dropdown} From the command line

    tik people add "John Smith" --login jsmith --email john@example.com
    tik people list
    tik people whoami --project /projects/The_Lighthouse

    tik access show
    tik access grant jsmith lead --project /projects/The_Lighthouse --at Shots/SQ010
    tik access can create_task --project /projects/The_Lighthouse --at Shots/SQ020
    tik access preview --mode guardrails

`tik access can` explains a refusal, and `tik access preview` lists who would lose what before
you change the mode.
:::

:::{dropdown} Every owner has left
Your IT person can appoint a new one from the studio folder itself:

    tik studio recover-owner /mnt/studio --principal "Jane Doe" --reason "The owner left"

It is recorded, and a red banner stays until another owner confirms it.
:::
