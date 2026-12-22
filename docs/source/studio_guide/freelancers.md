# Freelancers

Someone outside the studio can work on a task without your VPN and without access to your files. They see
only the tasks you give them, and what they publish waits for you in an **inbox**.

```{tik-diagram} gateway
```

This needs a small program, the **gateway**, on a studio computer. Your IT person
[sets it up once](gateway.md).

## Your part

1. **Invite** them to one or more tasks. Whoever runs the gateway does this, and gives you a line
   that starts with `tik-invite:`. Send it to the freelancer privately. It works once, for seven days.
2. **Look at what arrives:**

   ```
   tik inbox list /projects/The_Lighthouse
   ```

3. **Check it** with the same checks a publish of yours would run:

   ```
   tik inbox validate /projects/The_Lighthouse <submission>
   ```

4. **Accept it**, and it becomes a normal live publish that names its author. Or **reject it** with a reason
   they will read:

   ```
   tik inbox accept /projects/The_Lighthouse <submission>
   tik inbox reject /projects/The_Lighthouse <submission> --reason "Wrong frame range"
   ```

5. When the job ends, have the seat **revoked**. It stops working at once. Files they have already
   downloaded stay with them.

The inbox has no window in the hub yet, so this is done in a terminal.

## Their part

```
tik seat join tik-invite:...
tik seat pull
```

This signs them in and brings the files their task needs into a folder laid out like the
project. They work in their own DCC, and send their work back with:

```
tik seat save Shots/SQ010/SH0010/Animation shot.ma --work main --dcc maya
tik seat submit <work version id> --element scene=shot_publish.ma --entry scene
tik seat status
```

`tik seat status` lists their tasks and says whether each submission was accepted.

When the job is done:

```
tik seat leave
```

This forgets the login on their computer. It deletes no files, and says which folder they are in. If the
newest work version of a work was never submitted, it stops and names it; `--yes` leaves anyway. You
still have the seat until you revoke it, and to come back they need a new invitation.
