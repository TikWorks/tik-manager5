# Setting up a studio

You do not need any of this to use Tik Manager on your own. Come here when several people share
projects and you want them to share settings, roles and plugins too.

```{tik-diagram} studio
```

A **studio folder** is an ordinary folder that everyone can reach. Tik Manager 4 called it the commons. It
holds what your projects have in common, so you set it once.

## A sensible order

1. [Make the studio folder](studio-folder.md) and point your computers at it.
2. [Add people and give them roles](people-and-roles.md).
3. [Look through the settings](settings.md), and set the ones you care about for the whole studio.
4. [Decide what each category checks and writes](categories.md) when it publishes.
5. [Install it everywhere](deploy.md).

Coming from Tik Manager 4? [Bring your commons and projects along](migrating-from-tm4.md) instead of
starting from step 1.

## When you need more

::::{grid} 1 2 2 3
:gutter: 3

:::{grid-item-card} Protect the studio folder
:link: protecting
:link-type: doc

So that only admins can change roles and settings.
:::
:::{grid-item-card} Share through Dropbox or Drive
:link: relay
:link-type: doc

The relay keeps version numbers unique on synced folders.
:::
:::{grid-item-card} Let freelancers in
:link: gateway
:link-type: doc

The gateway gives them their tasks, and nothing else.
:::
::::

```{toctree}
:hidden:

studio-folder
people-and-roles
settings
categories
deploy
protecting
security-model
relay
gateway
migrating-from-tm4
```
